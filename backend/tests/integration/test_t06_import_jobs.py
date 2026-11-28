"""T06: import commit and screening as durable jobs. Idempotent re-runs and fenced business effects."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from accounts.models import Membership
from cases.models import Candidate
from inventory.models import InventoryImport, InventoryItem, InventoryRevision
from inventory.services import create_import, request_commit
from jobs import queue, runner
from jobs.handlers import commit_import_job
from jobs.models import Job, JobEvent
from tests.t00 import T00_MAPPING, csv_bytes
from tests.t05 import ctx_for

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def staged_world(tenant_a):
    call_command("load_cpsc_fixture", verbosity=0)
    operator = ctx_for(tenant_a, "operator@a.test", operator=True)
    staged = create_import(operator, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
    return operator, staged


def request(operator, staged, exclude=True):
    with transaction.atomic():  # The view runs this inside the idempotency transaction.
        return request_commit(
            operator,
            staged.id,
            expected_file_sha256=staged.file_sha256,
            expected_mapping_sha256=staged.mapping_sha256,
            exclude_invalid_rows=exclude,
        )[1]


def stock_counts():
    return InventoryItem.objects.count(), InventoryRevision.objects.count()


def test_commit_job_applies_once_then_screening_runs(staged_world):
    operator, staged = staged_world
    job = request(operator, staged)
    assert request(operator, staged).pk == job.pk  # One commit job per import.
    assert stock_counts() == (0, 0)

    outcomes = runner.run_until_idle()
    assert [o for _, o in outcomes] == ["succeeded", "succeeded"]
    assert stock_counts() == (4, 4)
    assert InventoryImport.objects.get(pk=staged.pk).status == "committed"
    screening = Job.objects.get(kind="cases.screen_inventory")
    assert screening.result["candidates"] == Candidate.objects.count() > 0


def test_stale_commit_worker_cannot_apply_rows_and_takeover_applies_once(staged_world):
    operator, staged = staged_world
    job = request(operator, staged)
    stale = queue.claim("worker-a")
    Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    current = queue.claim("worker-b")

    # The stale worker runs the real handler: the fence rejects it before any row is applied.
    assert runner.run_lease(stale, heartbeat_seconds=5) == "stale"
    assert stock_counts() == (0, 0)
    assert runner.run_lease(current, heartbeat_seconds=5) == "succeeded"
    assert stock_counts() == (4, 4)
    assert JobEvent.objects.filter(job=job, kind="stale_rejected").count() == 1


def test_completion_event_failure_rolls_back_business_writes_and_retries(staged_world, monkeypatch):
    operator, staged = staged_world
    job = request(operator, staged)
    lease = queue.claim("worker-finish-failure")
    contexts = []
    real_handler = runner.HANDLERS["inventory.commit_import"]
    real_event = queue._event

    def capture_context(ctx):
        contexts.append(ctx)
        return real_handler(ctx)

    def fail_success_event(job, kind, **kwargs):
        if kind == JobEvent.Kind.SUCCEEDED:
            raise RuntimeError("synthetic completion event failure")
        return real_event(job, kind, **kwargs)

    monkeypatch.setitem(runner.HANDLERS, "inventory.commit_import", capture_context)
    monkeypatch.setattr(queue, "_event", fail_success_event)

    assert runner.run_lease(lease, heartbeat_seconds=5) == "retry"
    assert len(contexts) == 1 and contexts[0].committed is False
    assert stock_counts() == (0, 0)
    assert InventoryImport.objects.get(pk=staged.pk).status == "previewed"
    assert not Job.objects.filter(kind="cases.screen_inventory").exists()
    assert not JobEvent.objects.filter(job=job, kind=JobEvent.Kind.SUCCEEDED).exists()
    updated = Job.objects.get(pk=job.pk)
    assert updated.status == Job.Status.QUEUED
    assert updated.last_error_code == "RuntimeError"


def test_rerunning_the_commit_handler_is_idempotent(staged_world):
    operator, staged = staged_world
    job = request(operator, staged)
    runner.run_until_idle()
    before = stock_counts()

    # A second job for the same import (as after a crash between effect and acknowledgement).
    rerun = queue.enqueue("inventory.commit_import", job.payload, tenant=job.tenant, actor=job.created_by)[0]
    assert runner.run_until_idle() == [(rerun.pk, "succeeded")]
    assert stock_counts() == before
    assert Job.objects.get(pk=rerun.pk).result["replayed"] is True
    assert Job.objects.filter(kind="cases.screen_inventory").count() == 1  # Screening deduplicated too.


def test_invalid_request_creates_no_job_and_bad_payload_dies_without_retry(staged_world):
    from inventory.services import ImportConflict

    operator, staged = staged_world
    with pytest.raises(ImportConflict), transaction.atomic():
        request_commit(
            operator, staged.id, expected_file_sha256="0" * 64, expected_mapping_sha256=staged.mapping_sha256
        )
    assert not Job.objects.exists()

    job = request(operator, staged)
    Job.objects.filter(pk=job.pk).update(payload={**job.payload, "expected_file_sha256": "0" * 64})
    assert runner.run_until_idle() == [(job.pk, "dead")]
    dead = Job.objects.get(pk=job.pk)
    assert (dead.attempts, dead.last_error_code) == (1, "import_conflict")
    assert stock_counts() == (0, 0)


def test_revoked_requester_stops_the_job_before_any_effect(staged_world):
    operator, staged = staged_world
    job = request(operator, staged)
    Membership.objects.filter(pk=operator.membership.pk).update(revoked_at=timezone.now())
    assert runner.run_until_idle() == [(job.pk, "dead")]
    assert Job.objects.get(pk=job.pk).last_error_code == "requester_no_access"
    assert stock_counts() == (0, 0)


def test_handler_requires_a_current_lease(staged_world):
    operator, staged = staged_world
    job = request(operator, staged)
    lease = queue.claim("w")
    Job.objects.filter(pk=job.pk).update(lease_token=None, status="queued")  # Fence broken underneath.
    with pytest.raises(queue.StaleLease):
        commit_import_job(runner.JobContext(lease))
    assert stock_counts() == (0, 0)
