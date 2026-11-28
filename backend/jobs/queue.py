"""Queue primitives (master guide Â§6.4 rules 1-2, Â§6.5).

- `enqueue` writes the job inside the caller's transaction; an on_commit hook only wakes workers.
- `claim` is one short transaction using SELECT ... FOR UPDATE SKIP LOCKED. It increments the
  attempt counter, which is never reset, and issues a fresh random lease token.
- `extend`, `complete`, `fail` and `fenced` all require the current token and an unexpired lease.
  A slow worker whose lease was taken over cannot change the job or commit its business effects.
"""

import random
import threading
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from jobs.models import Job, JobEvent

LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 15
MAX_ATTEMPTS = 3
# Retry delays after attempt 1, 2, 3 (Â§6.5: about 5/30/120 s), each jittered by Â±20%.
RETRY_DELAYS = (5, 30, 120)
JITTER = 0.2

_wake = threading.Event()  # Set after a commit that enqueued work; the worker also polls.


class StaleLease(Exception):
    """The caller's lease token is no longer current: another worker owns the job, or it expired."""


class PermanentJobError(Exception):
    """Invalid data or authorization: the job goes straight to dead (Â§6.5)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass
class Lease:
    job_id: uuid.UUID
    token: uuid.UUID
    attempt: int
    kind: str
    payload: dict
    worker: str
    lease_seconds: int = LEASE_SECONDS
    lost: threading.Event = field(default_factory=threading.Event)


def retry_delay(attempt: int, rng: random.Random | None = None) -> float:
    base = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS)) - 1]
    return base * (1 + (rng or random).uniform(-JITTER, JITTER))


def _event(job: Job, kind: str, *, worker: str = "", actor=None, **detail) -> None:
    JobEvent.objects.create(
        job=job, kind=kind, attempt=job.attempts, worker=worker, actor=actor, detail=detail
    )


def enqueue(
    kind: str,
    payload: dict | None = None,
    *,
    tenant=None,
    actor=None,
    dedupe_key: str | None = None,
    priority: int = 0,
    available_at=None,
    max_attempts: int = MAX_ATTEMPTS,
    schedule_name: str | None = None,
    scheduled_slot=None,
) -> tuple[Job, bool]:
    """Create a job in the current transaction. Returns (job, created).

    A dedupe-key or schedule-slot hit returns the existing job instead of creating another.
    """
    unique = {"dedupe_key": dedupe_key} if dedupe_key else None
    if schedule_name:
        unique = {"schedule_name": schedule_name, "scheduled_slot": scheduled_slot}
    if unique:
        existing = Job.objects.filter(**unique).first()
        if existing is not None:
            return existing, False
    try:
        with transaction.atomic():
            job = Job.objects.create(
                kind=kind,
                payload=payload or {},
                tenant=tenant,
                created_by=actor,
                dedupe_key=dedupe_key,
                priority=priority,
                available_at=available_at or timezone.now(),
                max_attempts=max_attempts,
                schedule_name=schedule_name,
                scheduled_slot=scheduled_slot,
            )
            _event(job, JobEvent.Kind.ENQUEUED, actor=actor)
    except IntegrityError:
        if not unique:
            raise
        return Job.objects.get(**unique), False  # A concurrent enqueue won the unique key.
    transaction.on_commit(_wake.set)
    return job, True


def claim(worker: str, *, kinds=None, lease_seconds: int = LEASE_SECONDS) -> Lease | None:
    """Lease the next available job, or reclaim one whose lease expired. One short transaction."""
    now = timezone.now()
    with transaction.atomic():
        ready = Q(status=Job.Status.QUEUED, available_at__lte=now) | Q(
            status=Job.Status.LEASED, lease_expires_at__lt=now
        )
        candidates = Job.objects.filter(ready)
        if kinds:
            candidates = candidates.filter(kind__in=list(kinds))
        job = candidates.select_for_update(skip_locked=True).order_by("-priority", "available_at").first()
        if job is None:
            return None
        if job.status == Job.Status.LEASED:
            _event(job, JobEvent.Kind.LEASE_EXPIRED, worker=worker, previous_worker=job.leased_by)
            if job.attempts >= job.max_attempts:
                _mark_dead(job, "lease_expired_max_attempts", worker)
                return None
        job.status = Job.Status.LEASED
        job.attempts += 1
        job.lease_token = uuid.uuid4()
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.leased_by = worker[:100]
        job.save(
            update_fields=["status", "attempts", "lease_token", "lease_expires_at", "leased_by", "updated_at"]
        )
        _event(job, JobEvent.Kind.LEASED, worker=worker)
        return Lease(job.id, job.lease_token, job.attempts, job.kind, job.payload, worker, lease_seconds)


def _current(lease: Lease) -> Q:
    return Q(
        pk=lease.job_id,
        status=Job.Status.LEASED,
        lease_token=lease.token,
        lease_expires_at__gt=timezone.now(),
    )


def extend(lease: Lease) -> bool:
    """Renew the lease. Fenced: returns False (and marks the lease lost) if the token is not current."""
    updated = Job.objects.filter(_current(lease)).update(
        lease_expires_at=timezone.now() + timedelta(seconds=lease.lease_seconds), updated_at=timezone.now()
    )
    if not updated:
        lease.lost.set()
    return bool(updated)


def _locked_current(lease: Lease) -> Job:
    job = Job.objects.select_for_update().filter(_current(lease)).first()
    if job is None:
        lease.lost.set()
        raise StaleLease(f"lease for job {lease.job_id} attempt {lease.attempt} is no longer current")
    return job


def lock_current(lease: Lease) -> Job:
    """Fence an intermediate write: call inside the caller's transaction; raises StaleLease if superseded."""
    if not connection.in_atomic_block:
        raise RuntimeError("lock_current must run inside a transaction")
    return _locked_current(lease)


def _finish(job: Job, result, worker: str) -> None:
    job.status = Job.Status.SUCCEEDED
    job.result = result
    job.lease_token = None
    job.lease_expires_at = None
    job.finished_at = timezone.now()
    job.save(
        update_fields=["status", "result", "lease_token", "lease_expires_at", "finished_at", "updated_at"]
    )
    _event(job, JobEvent.Kind.SUCCEEDED, worker=worker)


class fenced:
    """Context manager: one transaction in which business writes and completion share the fence.

    The job row is locked FOR UPDATE with the caller's token. If the token is stale, nothing runs.
    On a clean exit the job is marked succeeded with `self.result` in the same transaction.
    """

    def __init__(self, lease: Lease):
        self.lease = lease
        self.result = None
        self._atomic = transaction.atomic()

    def __enter__(self):
        self._atomic.__enter__()
        try:
            self.job = _locked_current(self.lease)
        except BaseException as exc:
            self._atomic.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            try:
                _finish(self.job, self.result, self.lease.worker)
            except BaseException as error:
                self._atomic.__exit__(type(error), error, error.__traceback__)
                raise
        return self._atomic.__exit__(exc_type, exc, tb)


def complete(lease: Lease, result=None) -> None:
    with fenced(lease) as tx:
        tx.result = result


def fail(lease: Lease, code: str, *, permanent: bool = False, rng: random.Random | None = None) -> str:
    """Record a failed attempt. Returns the new status. Fenced like completion."""
    with transaction.atomic():
        job = _locked_current(lease)
        job.last_error_code = code[:60]
        job.lease_token = None
        job.lease_expires_at = None
        if permanent or job.attempts >= job.max_attempts:
            _mark_dead(job, code, lease.worker, permanent=permanent)
            return job.status
        delay = retry_delay(job.attempts, rng)
        job.status = Job.Status.QUEUED
        job.available_at = timezone.now() + timedelta(seconds=delay)
        job.save(
            update_fields=[
                "status",
                "last_error_code",
                "lease_token",
                "lease_expires_at",
                "available_at",
                "updated_at",
            ]
        )
        _event(
            job, JobEvent.Kind.RETRY_SCHEDULED, worker=lease.worker, code=code, delay_seconds=round(delay, 3)
        )
        return job.status


def _mark_dead(job: Job, code: str, worker: str, *, permanent: bool = False) -> None:
    job.status = Job.Status.DEAD
    job.last_error_code = code[:60]
    job.lease_token = None
    job.lease_expires_at = None
    job.finished_at = timezone.now()
    job.save(
        update_fields=[
            "status",
            "last_error_code",
            "lease_token",
            "lease_expires_at",
            "finished_at",
            "updated_at",
        ]
    )
    _event(job, JobEvent.Kind.DEAD, worker=worker, code=code, permanent=permanent)


def release(lease: Lease) -> None:
    """Give a job back at shutdown without finishing it. Fenced; the attempt still counts."""
    with transaction.atomic():
        job = _locked_current(lease)
        job.status = Job.Status.QUEUED
        job.lease_token = None
        job.lease_expires_at = None
        job.available_at = timezone.now()
        job.save(update_fields=["status", "lease_token", "lease_expires_at", "available_at", "updated_at"])
        _event(job, JobEvent.Kind.RELEASED, worker=lease.worker)


def record_stale(lease: Lease) -> None:
    """Note that a stale holder tried to act. Written outside its rolled-back transaction."""
    job = Job.objects.filter(pk=lease.job_id).first()
    if job is not None:
        JobEvent.objects.create(
            job=job, kind=JobEvent.Kind.STALE_REJECTED, attempt=lease.attempt, worker=lease.worker, detail={}
        )


def reclaim_expired(worker: str = "maintenance") -> dict:
    """Return expired leases to the queue with backoff, or to dead at the attempt cap. Never runs handlers."""
    counts = {"requeued": 0, "dead": 0}
    now = timezone.now()
    while True:
        with transaction.atomic():
            job = (
                Job.objects.select_for_update(skip_locked=True)
                .filter(status=Job.Status.LEASED, lease_expires_at__lt=now)
                .first()
            )
            if job is None:
                return counts
            _event(job, JobEvent.Kind.LEASE_EXPIRED, worker=worker, previous_worker=job.leased_by)
            if job.attempts >= job.max_attempts:
                _mark_dead(job, "lease_expired_max_attempts", worker)
                counts["dead"] += 1
                continue
            job.status = Job.Status.QUEUED
            job.lease_token = None
            job.lease_expires_at = None
            job.last_error_code = "lease_expired"
            job.available_at = now + timedelta(seconds=retry_delay(job.attempts))
            job.save(
                update_fields=[
                    "status",
                    "lease_token",
                    "lease_expires_at",
                    "last_error_code",
                    "available_at",
                    "updated_at",
                ]
            )
            counts["requeued"] += 1


def recover_stopped_leases(*, original_workers_stopped: bool = False) -> dict:
    """Operator-only restore boundary: the original workers MUST already be stopped/fenced.

    Never reset attempts or execute handlers. Interrupted assistant jobs are terminal: their
    uncertain transport intents must be reconciled, never replayed. Ordinary jobs use the existing
    expiry/backoff/dead-at-cap path. Run assistant reconciliation after this transaction commits.
    """
    if not original_workers_stopped:
        raise ValueError("Stop/fence all original workers before recovering restored leases.")
    now = timezone.now()
    assistant_jobs = 0
    with transaction.atomic():
        for job in Job.objects.select_for_update().filter(status=Job.Status.LEASED).order_by("id"):
            if job.kind == "assistant.case_run":
                _event(job, JobEvent.Kind.LEASE_EXPIRED, worker="restore", previous_worker=job.leased_by)
                _mark_dead(job, "restore_worker_lost", "restore", permanent=True)
                assistant_jobs += 1
            else:
                job.lease_expires_at = now - timedelta(microseconds=1)
                job.save(update_fields=["lease_expires_at", "updated_at"])
    return {"assistant_jobs_closed": assistant_jobs, **reclaim_expired(worker="restore")}


class NotRetryable(Exception):
    pass


def operator_retry(job_id, *, actor, reason: str) -> Job:
    """Requeue a dead or cancelled job once, keeping its attempt history (Â§6.5: never reset counters)."""
    if not reason or not reason.strip():
        raise NotRetryable("A reason is required.")
    with transaction.atomic():
        job = Job.objects.select_for_update().filter(pk=job_id).first()
        if job is None:
            raise NotRetryable("No such job.")
        if job.status not in (Job.Status.DEAD, Job.Status.CANCELLED):
            raise NotRetryable(f"Only dead or cancelled jobs can be retried (status is {job.status}).")
        job.status = Job.Status.QUEUED
        job.available_at = timezone.now()
        job.max_attempts = job.attempts + 1  # One more attempt; the counter itself is untouched.
        job.finished_at = None
        job.save(update_fields=["status", "available_at", "max_attempts", "finished_at", "updated_at"])
        _event(job, JobEvent.Kind.OPERATOR_RETRY, actor=actor, reason=reason.strip()[:500])
        if job.tenant_id is not None:
            from audit.models import AuditEvent

            AuditEvent.objects.create(
                tenant_id=job.tenant_id,
                actor=actor,
                action="job.operator_retry",
                object_type="Job",
                object_id=job.pk,
                metadata={"kind": job.kind, "attempts": job.attempts, "reason": reason.strip()[:500]},
            )
    transaction.on_commit(_wake.set)
    return job


def backend_pid() -> int:
    with connection.cursor() as cursor:
        cursor.execute("select pg_backend_pid()")
        return cursor.fetchone()[0]
