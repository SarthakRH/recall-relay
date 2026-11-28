"""T06 queue core on real PostgreSQL: enqueue, claims, fencing, heartbeat, retry, scheduler, maintenance."""

import json
import random
import threading
import time
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from jobs import queue, runner, scheduler
from jobs.models import Job, JobEvent

pytestmark = pytest.mark.django_db(transaction=True)


def synthetic(seconds=0.0, **extra):
    return queue.enqueue("synthetic.sleep", {"seconds": seconds, **extra})[0]


def events(job_id) -> list[str]:
    return list(JobEvent.objects.filter(job_id=job_id).order_by("id").values_list("kind", flat=True))


def expire(lease_or_job_id):
    job_id = getattr(lease_or_job_id, "job_id", lease_or_job_id)
    Job.objects.filter(pk=job_id).update(lease_expires_at=timezone.now() - timedelta(seconds=1))


def race(workers):
    barrier = threading.Barrier(len(workers))
    results = [None] * len(workers)

    def run(index, work):
        try:
            barrier.wait(timeout=10)
            results[index] = work()
        except Exception as exc:  # Surface anything unexpected in the assertion.
            results[index] = f"error: {exc!r}"
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(i, w)) for i, w in enumerate(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results


# --- Transactional enqueue -------------------------------------------------------------------


def test_enqueue_is_part_of_the_callers_transaction():
    with pytest.raises(RuntimeError), transaction.atomic():
        synthetic(marker="rolled-back")
        raise RuntimeError("business write failed")
    assert not Job.objects.exists()

    queue._wake.clear()
    with transaction.atomic():
        job = synthetic(marker="kept")
        assert not queue._wake.is_set()  # Workers are only woken after commit.
    assert queue._wake.is_set()
    assert Job.objects.get().pk == job.pk and events(job.pk) == ["enqueued"]


def test_dedupe_key_returns_the_existing_job_even_under_concurrency():
    results = race([lambda: queue.enqueue("synthetic.sleep", {}, dedupe_key="import-commit:x")] * 6)
    jobs = {job.pk for job, _ in results}
    assert len(jobs) == 1 and sum(created for _, created in results) == 1
    assert Job.objects.count() == 1


# --- Claims ------------------------------------------------------------------------------------


@pytest.mark.parametrize("jobs", [1, 3])
def test_competing_claims_give_one_valid_lease_holder_per_job(jobs):
    for _ in range(jobs):
        synthetic()
    leases = race([lambda i=i: queue.claim(f"w{i}") for i in range(8)])
    held = [lease for lease in leases if lease is not None]
    assert all(not isinstance(lease, str) for lease in leases), leases
    assert len(held) == jobs and len({lease.job_id for lease in held}) == jobs
    assert set(Job.objects.values_list("status", "attempts")) == {("leased", 1)}


def test_claim_respects_priority_and_availability():
    later = queue.enqueue("synthetic.sleep", {}, available_at=timezone.now() + timedelta(hours=1))[0]
    low = synthetic()
    high = queue.enqueue("synthetic.sleep", {}, priority=10)[0]
    assert queue.claim("w").job_id == high.pk
    assert queue.claim("w").job_id == low.pk
    assert queue.claim("w") is None and Job.objects.get(pk=later.pk).status == "queued"


# --- Fencing -----------------------------------------------------------------------------------


def test_stale_lease_holder_cannot_extend_complete_fail_or_commit_effects():
    job = synthetic()
    stale = queue.claim("worker-a")
    expire(stale)
    current = queue.claim("worker-b")  # Takeover after expiry: new token, attempt 2.
    assert current.job_id == job.pk and current.attempt == 2 and current.token != stale.token

    assert queue.extend(stale) is False and stale.lost.is_set()
    for action in (lambda: queue.complete(stale, {"from": "a"}), lambda: queue.fail(stale, "x")):
        with pytest.raises(queue.StaleLease):
            action()
    effects = []
    with pytest.raises(queue.StaleLease), queue.fenced(stale):
        effects.append("a wrote")  # Never runs: the fence fails before the body.
    assert effects == []

    assert queue.extend(current) is True
    queue.complete(current, {"from": "b"})
    final = Job.objects.get(pk=job.pk)
    assert (final.status, final.result, final.attempts) == ("succeeded", {"from": "b"}, 2)
    assert events(job.pk) == ["enqueued", "leased", "lease_expired", "leased", "succeeded"]


def test_runner_records_a_stale_holder_and_changes_nothing():
    job = synthetic(seconds=0.4)
    stale = queue.claim("worker-a")

    def takeover():
        time.sleep(0.15)
        expire(stale)
        queue.claim("worker-b")
        connection.close()

    thief = threading.Thread(target=takeover)
    thief.start()
    outcome = runner.run_lease(stale, heartbeat_seconds=0.05)
    thief.join()
    assert outcome == "stale"
    final = Job.objects.get(pk=job.pk)
    assert final.status == "leased" and final.leased_by == "worker-b" and final.result is None
    assert "stale_rejected" in events(job.pk)


def test_heartbeat_uses_its_own_connection_and_keeps_a_long_job_alive():
    job = synthetic(seconds=1.6, interruptible=False)
    lease = queue.claim("w", lease_seconds=1)  # Shorter than the job: only the heartbeat keeps it.
    main_pid = queue.backend_pid()
    heartbeat = runner.Heartbeat(lease, interval=0.25)
    heartbeat.start()
    try:
        assert runner.HANDLERS["synthetic.sleep"](runner.JobContext(lease))["attempt"] == 1
    finally:
        heartbeat.stop()
    assert heartbeat.renewals >= 4
    assert heartbeat.backend_pids and main_pid not in heartbeat.backend_pids
    assert Job.objects.get(pk=job.pk).status == "succeeded"


# --- Retry and dead ----------------------------------------------------------------------------


def test_transient_failures_retry_with_jittered_backoff_then_die_at_three_attempts():
    job = synthetic(fail="transient")
    delays = []
    for attempt in (1, 2, 3):
        Job.objects.filter(pk=job.pk).update(available_at=timezone.now())
        lease = queue.claim("w")
        assert lease.attempt == attempt
        before = timezone.now()
        assert runner.run_lease(lease, heartbeat_seconds=5) == ("retry" if attempt < 3 else "dead")
        row = Job.objects.get(pk=job.pk)
        if attempt < 3:
            delays.append((row.available_at - before).total_seconds())
    assert 4.0 <= delays[0] <= 6.1 and 24.0 <= delays[1] <= 36.1  # 5 s and 30 s, ±20%.
    final = Job.objects.get(pk=job.pk)
    assert (final.status, final.attempts, final.last_error_code) == ("dead", 3, "RuntimeError")


def test_retry_delay_jitter_bounds_and_spread():
    rng = random.Random(7)
    samples = [queue.retry_delay(1, rng) for _ in range(200)]
    assert min(samples) >= 4.0 and max(samples) <= 6.0 and len({round(s, 3) for s in samples}) > 50
    assert 96 <= queue.retry_delay(3, rng) <= 144


def test_permanent_and_unknown_kind_failures_go_straight_to_dead():
    bad = synthetic(fail="permanent")
    unknown = queue.enqueue("no.such.kind", {})[0]
    outcomes = dict(runner.run_until_idle())
    assert outcomes == {bad.pk: "dead", unknown.pk: "dead"}
    assert Job.objects.get(pk=bad.pk).last_error_code == "synthetic_invalid"
    assert Job.objects.get(pk=unknown.pk).attempts == 1


def test_expired_lease_at_the_attempt_cap_is_dead_not_rerun():
    job = queue.enqueue("synthetic.sleep", {}, max_attempts=1)[0]
    expire(queue.claim("w"))
    assert queue.claim("w2") is None
    assert Job.objects.get(pk=job.pk).status == "dead"
    assert events(job.pk)[-2:] == ["lease_expired", "dead"]


# --- Operator retry ------------------------------------------------------------------------------


def test_operator_retry_is_audited_keeps_the_counter_and_needs_staff(tenant_a):
    staff = User.objects.create_user("ops@platform.test", "test-only-Passphrase-4829", is_staff=True)
    plain = User.objects.create_user("plain@platform.test", "test-only-Passphrase-4829")
    job = queue.enqueue("synthetic.sleep", {"fail": "permanent"}, tenant=tenant_a)[0]
    runner.run_until_idle()

    with pytest.raises(CommandError):
        call_command("retry_job", str(job.pk), actor=plain.email, reason="try again")
    with pytest.raises(CommandError):
        call_command("retry_job", str(job.pk), actor=staff.email, reason="   ")
    out = StringIO()
    call_command("retry_job", str(job.pk), actor=staff.email, reason="Fixed the input", stdout=out)
    assert json.loads(out.getvalue()) == {
        "job_id": str(job.pk),
        "status": "queued",
        "attempts": 1,
        "max_attempts": 2,
    }

    event = JobEvent.objects.get(job=job, kind="operator_retry")
    assert event.actor == staff and event.detail == {"reason": "Fixed the input"}
    audit = AuditEvent.objects.get(action="job.operator_retry")
    assert audit.object_id == job.pk and audit.actor == staff and audit.tenant_id == tenant_a.id
    with pytest.raises(CommandError):  # Only dead or cancelled jobs.
        call_command("retry_job", str(job.pk), actor=staff.email, reason="again")
    assert queue.claim("w").attempt == 2  # The counter continues from 1; it never resets.


# --- Scheduler -------------------------------------------------------------------------------------


HOURLY = {"maintenance": scheduler.Schedule(kind="synthetic.sleep", period=timedelta(hours=1))}


def test_scheduler_restart_and_competing_ticks_create_one_job_per_slot():
    now = datetime(2026, 10, 3, 10, 17, tzinfo=UTC)
    first = scheduler.tick(now, HOURLY)
    again = scheduler.tick(now + timedelta(minutes=20), HOURLY)  # A restart inside the same slot.
    assert first[0]["created"] and not again[0]["created"]
    racing = race([lambda: scheduler.tick(now + timedelta(minutes=5), HOURLY)] * 5)
    assert all(not r[0]["created"] for r in racing)
    assert Job.objects.count() == 1
    assert Job.objects.get().scheduled_slot == datetime(2026, 10, 3, 10, 0, tzinfo=UTC)


def test_scheduler_catches_up_at_most_one_overdue_slot_after_downtime():
    start = datetime(2026, 10, 3, 1, 5, tzinfo=UTC)
    scheduler.tick(start, HOURLY)
    scheduler.tick(start + timedelta(hours=9, minutes=30), HOURLY)  # Nine slots were missed.
    slots = list(Job.objects.order_by("scheduled_slot").values_list("scheduled_slot", flat=True))
    assert slots == [datetime(2026, 10, 3, 1, 0, tzinfo=UTC), datetime(2026, 10, 3, 10, 0, tzinfo=UTC)]


def test_only_one_scheduler_leader_at_a_time_and_release_hands_over():
    events_log = []
    a_holds = threading.Event()
    a_release = threading.Event()

    def leader_a():
        events_log.append(("a", scheduler.try_become_leader()))
        a_holds.set()
        a_release.wait(10)
        scheduler.release_leadership()

    thread_a = threading.Thread(target=leader_a)
    thread_a.start()
    a_holds.wait(10)

    def contender():
        try:
            return scheduler.try_become_leader()
        finally:
            connection.close()  # Closing the session drops any lock it took.

    assert race([contender] * 3) == [False, False, False]
    a_release.set()
    thread_a.join(10)
    results = race([contender])
    assert events_log == [("a", True)] and results == [True]


# --- Maintenance ------------------------------------------------------------------------------------


def test_maintenance_once_reclaims_expired_leases_and_reports_health():
    retry_job = synthetic()
    capped = queue.enqueue("synthetic.sleep", {}, max_attempts=1)[0]
    leases = [queue.claim("w"), queue.claim("w")]  # Claim both, then let both leases expire.
    for lease in leases:
        expire(lease)
    out = StringIO()
    call_command("maintenance", "--once", stdout=out)
    report = json.loads(out.getvalue())
    assert report["reclaimed_leases"] == {"requeued": 1, "dead": 1}
    assert Job.objects.get(pk=retry_job.pk).status == "queued"
    assert Job.objects.get(pk=capped.pk).status == "dead"
    assert report["schedules"][0]["schedule"] == "maintenance" and report["schedules"][0]["created"]
    assert report["health"]["jobs_by_status"]["dead"] == 1
    assert report["deletion_processing"].startswith("not implemented")
    with pytest.raises(CommandError):
        call_command("maintenance")


# --- Completion failure rolls back (regression: fenced.__exit__ must not swallow _finish errors) ---


def _fail_final_job_update(monkeypatch):
    """Make the succeeded-row UPDATE in queue._finish raise, as a failed database write would."""
    real_save = Job.save

    def save(self, *args, **kwargs):
        if self.status == Job.Status.SUCCEEDED and "result" in (kwargs.get("update_fields") or ()):
            raise RuntimeError("synthetic final job update failure")
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(Job, "save", save)


def test_fenced_propagates_a_failed_final_job_update_and_rolls_back_business_writes(monkeypatch):
    from accounts.models import Tenant

    job = synthetic()
    lease = queue.claim("w")
    _fail_final_job_update(monkeypatch)

    with pytest.raises(RuntimeError, match="final job update"), queue.fenced(lease) as tx:
        Tenant.objects.create(name="Business write (synthetic)", slug="fenced-business-write")
        tx.result = {"wrote": True}

    assert not Tenant.objects.filter(slug="fenced-business-write").exists()
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.result, row.lease_token) == ("leased", None, lease.token)  # Lease untouched.
    assert "succeeded" not in events(job.pk)


@pytest.mark.parametrize("failure", ["job_update", "job_event"])
def test_runner_does_not_report_success_when_completion_fails(monkeypatch, failure):
    from accounts.models import Tenant

    contexts = []

    def writes_then_commits(ctx):
        contexts.append(ctx)
        with ctx.commit() as tx:
            Tenant.objects.create(name="Handler write (synthetic)", slug=f"handler-write-{failure}")
            tx.result = {"done": True}
        return tx.result

    monkeypatch.setitem(runner.HANDLERS, "synthetic.business", writes_then_commits)
    if failure == "job_update":
        _fail_final_job_update(monkeypatch)
    else:
        real_event = queue._event

        def fail_success_event(job, kind, **kwargs):
            if kind == JobEvent.Kind.SUCCEEDED:
                raise RuntimeError("synthetic completion event failure")
            return real_event(job, kind, **kwargs)

        monkeypatch.setattr(queue, "_event", fail_success_event)

    job = queue.enqueue("synthetic.business", {})[0]
    outcome = runner.run_lease(queue.claim("w"), heartbeat_seconds=5)

    assert outcome == "retry"  # Not "succeeded".
    assert contexts[0].committed is False
    assert not Tenant.objects.filter(slug=f"handler-write-{failure}").exists()
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.result, row.last_error_code) == ("queued", None, "RuntimeError")
    assert events(job.pk) == ["enqueued", "leased", "retry_scheduled"]


# --- Worker failure handling: recover from connection loss, fail loudly on anything else ---------

WORKER_BOUND_SECONDS = 15.0


def run_worker(*args, bound=WORKER_BOUND_SECONDS):
    """Run `manage.py worker` in this thread and return (exit code, log records, raw output, seconds).

    A watchdog sends SIGINT after `bound` seconds: a worker that would otherwise loop forever then
    shuts down with exit code 0, which fails the test's exit-code assertion instead of hanging.
    """
    import signal

    names = [name for name in ("SIGINT", "SIGTERM", "SIGBREAK") if hasattr(signal, name)]
    saved = {name: signal.getsignal(getattr(signal, name)) for name in names}
    done = threading.Event()

    def watchdog():
        if not done.wait(bound):
            signal.raise_signal(signal.SIGINT)

    threading.Thread(target=watchdog, daemon=True).start()
    out, code, started = StringIO(), 0, time.monotonic()
    try:
        call_command("worker", "--name", "test-worker", *args, stdout=out)
    except SystemExit as exc:
        code = exc.code
    finally:
        done.set()
        for name, handler in saved.items():
            signal.signal(getattr(signal, name), handler)
    raw = out.getvalue()
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    return code, records, raw, time.monotonic() - started


def stopped(records) -> dict:
    return next(r for r in records if r["event"] == "worker_stopped")


def test_worker_slot_recovers_from_a_temporary_connection_error(monkeypatch):
    from django.db import OperationalError

    job = synthetic(marker="after-db-error")
    real_run_next = runner.run_next
    calls = []

    def flaky_run_next(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            raise OperationalError("synthetic connection loss")
        return real_run_next(*args, **kwargs)

    monkeypatch.setattr(runner, "run_next", flaky_run_next)
    code, records, _, _ = run_worker(
        "--concurrency", "1", "--no-scheduler", "--exit-when-idle", "--poll-seconds", "0.05"
    )

    assert code == 0
    assert Job.objects.get(pk=job.pk).status == Job.Status.SUCCEEDED
    errors = [r for r in records if r["event"] == "slot_error"]
    assert [(r["error"], r["consecutive"]) for r in errors] == [
        ("OperationalError", 1),
        ("OperationalError", 2),
    ]
    assert stopped(records)["failure"] is None


def test_worker_scheduler_recovers_from_a_temporary_connection_error(monkeypatch):
    from django.db import OperationalError

    real_tick, calls = scheduler.tick, []

    def flaky_tick(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("synthetic connection loss")
        return real_tick(*args, **kwargs)

    monkeypatch.setattr(scheduler, "tick", flaky_tick)
    code, records, _, _ = run_worker(
        "--concurrency", "1", "--poll-seconds", "0.05", "--tick-seconds", "0.1", bound=3
    )

    assert code == 0  # Stopped by the watchdog's SIGINT; no failure was recorded.
    kinds = [r["event"] for r in records]
    assert kinds.count("scheduler_error") == 1 and kinds.count("scheduler_leader") == 2
    assert Job.objects.filter(schedule_name="maintenance").count() == 1
    assert stopped(records)["failure"] is None


def test_worker_exits_nonzero_on_a_permanent_programming_error(monkeypatch):
    from django.db import connection as db

    queue.enqueue("synthetic.sleep", {"seconds": 0, "marker": "payload-marker-must-not-be-logged"})

    def missing_table(*args, **kwargs):
        with db.cursor() as cursor:  # A real ProgrammingError from PostgreSQL (undefined table).
            cursor.execute(
                "select * from jobs_missing_table where id = %s", ["param-marker-must-not-be-logged"]
            )

    monkeypatch.setattr(runner, "run_next", missing_table)
    code, records, raw, seconds = run_worker(
        "--concurrency", "2", "--poll-seconds", "0.05", "--tick-seconds", "0.1"
    )

    assert code == 4 and seconds < WORKER_BOUND_SECONDS
    failure = stopped(records)["failure"]
    assert (failure["reason"], failure["error"], failure["sqlstate"]) == (
        "fatal_error",
        "ProgrammingError",
        "42P01",
    )
    assert "jobs_missing_table" in failure["detail"] and failure["where"]
    assert not [r for r in records if r["event"] == "slot_error"]  # Not retried as if transient.
    assert stopped(records)["unfinished_threads"] == []  # The other slot and the scheduler shut down.
    assert "payload-marker" not in raw and "param-marker" not in raw


@pytest.mark.parametrize("loop", ["slot", "scheduler"])
def test_worker_exits_nonzero_after_a_sustained_connection_outage(monkeypatch, loop):
    from django.db import OperationalError

    def down(*args, **kwargs):
        raise OperationalError("synthetic sustained outage")

    if loop == "slot":
        monkeypatch.setattr(runner, "run_next", down)
        extra = ["--no-scheduler"]
    else:
        monkeypatch.setattr(scheduler, "try_become_leader", down)
        extra = ["--tick-seconds", "0.1"]
    code, records, _, seconds = run_worker(
        "--concurrency", "1", "--poll-seconds", "0.05", "--max-db-outage-seconds", "0.6", *extra
    )

    assert code == 4 and 0.6 <= seconds < WORKER_BOUND_SECONDS
    failure = stopped(records)["failure"]
    assert (failure["reason"], failure["error"]) == ("db_outage", "OperationalError")
    assert failure["thread"] == ("slot0" if loop == "slot" else "scheduler")
    retries = [r for r in records if r["event"] == f"{loop}_error"]
    assert len(retries) >= 3 and retries[-1]["consecutive"] == len(retries)  # Backed off, then gave up.


class LostThread(BaseException):
    """Escapes `except Exception`, as an unexpected thread-ending error would."""


@pytest.mark.parametrize("loop", ["slot", "scheduler"])
def test_worker_detects_the_loss_of_a_required_thread(monkeypatch, loop):
    def lost(*args, **kwargs):
        raise LostThread()

    if loop == "slot":
        monkeypatch.setattr(runner, "run_next", lost)
    else:  # The slots stay healthy; only the scheduler is lost.
        monkeypatch.setattr(scheduler, "try_become_leader", lost)
    code, records, _, seconds = run_worker(
        "--concurrency", "2", "--poll-seconds", "0.05", "--tick-seconds", "0.1"
    )

    assert code == 4 and seconds < WORKER_BOUND_SECONDS
    failure = stopped(records)["failure"]
    assert (failure["reason"], failure["error"]) == ("fatal_error", "LostThread")
    assert failure["thread"] in (("slot0", "slot1") if loop == "slot" else ("scheduler",))
    assert stopped(records)["unfinished_threads"] == []


def test_worker_rejects_a_heartbeat_not_shorter_than_the_lease():
    # --exit-when-idle bounds the run: without validation the worker starts, idles and exits 0.
    bounded = ["--no-scheduler", "--exit-when-idle", "--poll-seconds", "0.05"]
    code, records, _, _ = run_worker("--lease-seconds", "10", "--heartbeat-seconds", "10", *bounded)
    assert code == "--heartbeat-seconds must be positive and shorter than --lease-seconds" and not records
    code, records, _, _ = run_worker("--max-db-outage-seconds", "0", *bounded)
    assert code == "--max-db-outage-seconds must be positive" and not records
