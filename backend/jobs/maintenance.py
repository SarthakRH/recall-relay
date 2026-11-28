"""`maintenance --once` and the hourly maintenance job (master guide §5.5 command table).

Deletion processing belongs to T17 and is reported as not implemented.
"""

from django.contrib.sessions.models import Session
from django.db.models import Count, Min
from django.utils import timezone

from jobs import queue, scheduler
from jobs.models import Job


def health_summary() -> dict:
    now = timezone.now()
    by_status = dict(Job.objects.values_list("status").annotate(n=Count("id")))
    oldest = Job.objects.filter(status=Job.Status.QUEUED, available_at__lte=now).aggregate(
        m=Min("available_at")
    )["m"]
    return {
        "jobs_by_status": {s: by_status.get(s, 0) for s in Job.Status.values},
        "oldest_ready_seconds": round((now - oldest).total_seconds(), 1) if oldest else 0,
        "expired_leases": Job.objects.filter(status=Job.Status.LEASED, lease_expires_at__lt=now).count(),
    }


def reconcile_abandoned_assistant_runs() -> dict:
    """T12: runs whose job became dead/cancelled/succeeded (or is missing) are closed, never replayed."""
    from assistant.agent import reconcile_abandoned_runs

    return reconcile_abandoned_runs()


def run_once(worker: str = "maintenance") -> dict:
    reclaimed = queue.reclaim_expired(worker)
    # After reclamation, so a job that just reached its attempt cap is seen as dead in the same pass.
    assistant_runs = reconcile_abandoned_assistant_runs()
    expired_sessions, _ = Session.objects.filter(expire_date__lt=timezone.now()).delete()
    schedules = scheduler.tick()
    return {
        "reclaimed_leases": reclaimed,
        "assistant_runs": assistant_runs,
        "expired_sessions_deleted": expired_sessions,
        "schedules": schedules,
        "deletion_processing": "not implemented (T17)",
        "health": health_summary(),
    }
