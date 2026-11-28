"""Execute one leased job with a heartbeat (master guide §6.5).

The heartbeat is a separate thread, so it holds its own Django database connection (connections
are per thread). It renews the lease every HEARTBEAT_SECONDS while the handler runs, including
during long external calls, and marks the lease lost the moment renewal is refused.
"""

import logging
import threading

from django.db import connection

from jobs import queue
from jobs.registry import HANDLERS

log = logging.getLogger("jobs")


class Heartbeat(threading.Thread):
    def __init__(self, lease: queue.Lease, interval: float, on_heartbeat=None):
        super().__init__(name=f"heartbeat-{lease.job_id}", daemon=True)
        self.lease = lease
        self.interval = interval
        self._halt = threading.Event()
        self.on_heartbeat = on_heartbeat
        self.renewals = 0
        self.backend_pids: set[int] = set()

    def run(self):
        try:
            while not self._halt.wait(self.interval):
                self.backend_pids.add(queue.backend_pid())
                if not queue.extend(self.lease):
                    log.warning("lease lost for job %s attempt %s", self.lease.job_id, self.lease.attempt)
                    return
                self.renewals += 1
                if self.on_heartbeat is not None:
                    self.on_heartbeat()
        except Exception:  # A database error must not kill the worker; the lease will simply expire.
            log.exception("heartbeat failed for job %s", self.lease.job_id)
            self.lease.lost.set()
        finally:
            connection.close()

    def stop(self):
        self._halt.set()
        self.join(timeout=self.interval + 5)


class JobContext:
    """What a handler receives. Business writes belong inside `with ctx.commit() as tx:`."""

    def __init__(self, lease: queue.Lease, stop_event: threading.Event | None = None):
        self.lease = lease
        self.payload = lease.payload
        self.stop_event = stop_event or threading.Event()
        self.committed = False

    def commit(self):
        ctx = self

        class _Commit(queue.fenced):
            def __exit__(self, exc_type, exc, tb):
                outcome = super().__exit__(exc_type, exc, tb)
                # Only a completed transaction can claim that business effects committed.
                if exc_type is None and not outcome:
                    ctx.committed = True
                return outcome

        return _Commit(self.lease)

    def check(self):
        """Handlers call this between steps; it stops work whose lease was lost."""
        if self.lease.lost.is_set():
            raise queue.StaleLease("lease lost")


def run_lease(
    lease: queue.Lease,
    *,
    heartbeat_seconds: float = queue.HEARTBEAT_SECONDS,
    stop_event=None,
    on_heartbeat=None,
) -> str:
    """Run the handler for a lease. Returns succeeded, retry, dead, released or stale."""
    handler = HANDLERS.get(lease.kind)
    if handler is None:
        return _fail(lease, "unknown_kind", permanent=True)
    heartbeat = Heartbeat(lease, heartbeat_seconds, on_heartbeat=on_heartbeat)
    heartbeat.start()
    ctx = JobContext(lease, stop_event)
    try:
        result = handler(ctx)
        heartbeat.stop()
        if not ctx.committed:
            queue.complete(lease, result)
        return "succeeded"
    except Exception as exc:
        heartbeat.stop()
        return _outcome_for(lease, exc)


def _outcome_for(lease: queue.Lease, exc: Exception) -> str:
    from jobs.handlers import Interrupted

    try:
        if isinstance(exc, queue.StaleLease):
            raise exc
        if isinstance(exc, Interrupted):
            queue.release(lease)
            return "released"
        if isinstance(exc, queue.PermanentJobError):
            return _fail(lease, exc.code, permanent=True)
        log.exception("job %s attempt %s failed", lease.job_id, lease.attempt, exc_info=exc)
        return _fail(lease, type(exc).__name__)
    except queue.StaleLease:
        queue.record_stale(lease)
        log.warning("stale lease rejected for job %s attempt %s", lease.job_id, lease.attempt)
        return "stale"


def _fail(lease, code, *, permanent=False) -> str:
    status = queue.fail(lease, code, permanent=permanent)  # Raises StaleLease if the fence fails.
    return "dead" if status == "dead" else "retry"


def run_next(
    worker: str,
    *,
    kinds=None,
    lease_seconds=queue.LEASE_SECONDS,
    heartbeat_seconds=queue.HEARTBEAT_SECONDS,
    stop_event=None,
    on_heartbeat=None,
):
    """Claim and run one job. Returns (job_id, outcome) or None when nothing is ready."""
    lease = queue.claim(worker, kinds=kinds, lease_seconds=lease_seconds)
    if lease is None:
        return None
    return lease.job_id, run_lease(
        lease, heartbeat_seconds=heartbeat_seconds, stop_event=stop_event, on_heartbeat=on_heartbeat
    )


def run_until_idle(worker: str = "inline", *, kinds=None, limit: int = 100) -> list:
    """Process ready jobs in this thread until none are ready. For tests and `maintenance --once`."""
    outcomes = []
    for _ in range(limit):
        step = run_next(worker, kinds=kinds)
        if step is None:
            break
        outcomes.append(step)
    return outcomes
