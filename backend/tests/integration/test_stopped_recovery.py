"""Restore boundary on disposable PostgreSQL; never invokes a provider or job handler."""

import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from jobs import queue
from jobs.models import Job, JobEvent

pytestmark = pytest.mark.django_db(transaction=True)


def test_recovery_requires_original_worker_attestation_and_leaves_lease_unchanged():
    job, _ = queue.enqueue("synthetic.sleep")
    lease = queue.claim("original-stopped-only-after-this-point")
    with pytest.raises(CommandError, match="Stop/fence"):
        call_command("recover_stopped_jobs")
    with pytest.raises(ValueError, match="Stop/fence"):
        queue.recover_stopped_leases()
    job.refresh_from_db()
    assert job.status == "leased" and job.lease_token == lease.token and job.attempts == 1


def test_recovery_preserves_attempts_backoff_events_and_invalidates_original_tokens():
    retry, _ = queue.enqueue("synthetic.sleep", {"marker": "retry"})
    first = queue.claim("original")
    capped, _ = queue.enqueue("synthetic.sleep", {"marker": "capped"}, max_attempts=1)
    second = queue.claim("original")
    succeeded, _ = queue.enqueue("synthetic.sleep", {"marker": "finished"})
    finished = queue.claim("original")
    queue.complete(finished, {"finished": True})
    before = timezone.now()
    output = StringIO()
    call_command("recover_stopped_jobs", original_workers_stopped=True, stdout=output)
    report = json.loads(output.getvalue())
    assert report["requeued"] == 1 and report["dead"] == 1
    retry.refresh_from_db()
    capped.refresh_from_db()
    succeeded.refresh_from_db()
    assert (retry.status, retry.attempts, retry.lease_token) == ("queued", 1, None)
    assert retry.available_at > before  # Standard retry backoff, not immediate raw SQL replay.
    assert (capped.status, capped.attempts) == ("dead", 1)
    assert succeeded.status == "succeeded" and succeeded.result == {"finished": True}
    for lease in (first, second):
        assert not queue.extend(lease)
        with pytest.raises(queue.StaleLease), queue.fenced(lease):
            raise AssertionError("old worker entered a business-effect transaction")
        with pytest.raises(queue.StaleLease):
            queue.complete(lease)
    event_count = JobEvent.objects.count()
    call_command("recover_stopped_jobs", original_workers_stopped=True, stdout=StringIO())
    assert JobEvent.objects.count() == event_count
    assert list(JobEvent.objects.filter(job=retry).values_list("kind", flat=True)) == [
        "enqueued",
        "leased",
        "lease_expired",
    ]
    assert Job.objects.filter(status="leased").count() == 0
