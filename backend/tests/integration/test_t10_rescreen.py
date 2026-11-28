"""Synthetic persisted notices and stock on PostgreSQL; no ingestion or model/network calls.

Notices are published through `recalls.publication.publish` (without its own job), and jobs are
delivered with the publication-keyed payload the feed uses.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import DatabaseError, IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone

from accounts.models import Tenant, User
from audit.models import AuditEvent
from cases import rescreen
from cases.detail import timeline
from cases.models import (
    Acknowledgement,
    Approval,
    Candidate,
    Case,
    Hold,
    Proposal,
    RescreenFanout,
    WorkspaceRescreen,
)
from inventory.models import InventoryImport, InventoryItem, InventoryRevision
from jobs import queue, runner
from jobs.models import Job, JobEvent
from recalls.feed_status import screening_status
from recalls.models import Recall, RecallIdentifier, RecallPublication, RecallRevision
from recalls.publication import publish, rescreen_dedupe_key, rescreen_payload

pytestmark = pytest.mark.django_db(transaction=True)


def revision(
    recall, number, *, title="Synthetic Acme heater", model="SYN100", remedy="Stop use", current=True
):
    rev = RecallRevision.objects.create(
        recall=recall,
        revision=number,
        content_hash=str(uuid.uuid4()),
        original_record={"Products": [{"Name": title}], "Remedies": [{"Name": remedy}]},
        payload_sha256="a" * 64,
        payload_label="synthetic T10",
        source_url="https://synthetic.invalid/",
        retrieved_at=timezone.now(),
        title=title,
        description="Synthetic test notice",
        extractor_version="test",
    )
    if model:
        RecallIdentifier.objects.create(
            revision=rev,
            kind="model",
            value_raw=model,
            value_norm=model,
            source_field="Description",
            span_start=0,
            span_end=len(model),
            quote=model,
            extractor_version="test",
        )
    if current:
        make_current(recall, rev)
    return rev


def make_current(recall, rev):
    publication = publish(recall, rev, observed_at=timezone.now(), rescreen=False)
    recall.save()
    return publication


def publication_of(rev):
    return rev.publications.order_by("-generation").first()


@pytest.fixture
def world():
    tenant = Tenant.objects.create(name="Synthetic T10", slug="synthetic-t10")
    user = User.objects.create_user("synthetic@t10.test")
    imported = InventoryImport.objects.create(
        tenant=tenant,
        submitted_by=user,
        file_name="synthetic.csv",
        file_size=0,
        file_sha256="b" * 64,
        source_bytes=b"",
        mapping={},
        mapping_sha256="c" * 64,
        status="committed",
    )
    recall = Recall.objects.create(source="cpsc", external_id="synthetic-t10", recall_number="SYN-T10")
    old = revision(recall, 1)
    item, stock = stock_item(tenant, user, imported, "stock-1")
    candidate = Candidate.objects.create(
        tenant=tenant,
        inventory_revision=stock,
        recall_revision=old,
        rule_version="match-v1",
        kind="exact",
        reasons={"summary": "Synthetic original match"},
        created_by=user,
    )
    case = Case.objects.create(
        tenant=tenant,
        inventory_item=item,
        recall=recall,
        opened_by=user,
        opened_reason="Synthetic investigation",
        last_candidate=candidate,
        last_screened_inventory_revision=stock,
        last_screened_recall_revision=old,
        last_screened_publication=publication_of(old),
    )
    historical = AuditEvent.objects.create(
        tenant=tenant,
        actor=user,
        action="case.opened",
        object_type="Case",
        object_id=case.pk,
        case=case,
        case_version=1,
    )
    proposal = Proposal.objects.create(
        tenant=tenant,
        case=case,
        type="internal_hold",
        payload={"synthetic": True},
        digest="d" * 64,
        case_version=1,
        inventory_revision=stock,
        recall_revision=old,
        evidence_hashes=[],
        expires_at=timezone.now() + timedelta(hours=1),
        created_by=user,
    )
    return tenant, user, imported, recall, old, item, stock, case, proposal, historical


def stock_item(tenant, user, imported, external_id, brand="Acme", model="SYN100"):
    item = InventoryItem.objects.create(tenant=tenant, external_id=external_id)
    stock = InventoryRevision.objects.create(
        tenant=tenant,
        item=item,
        revision=1,
        content_hash="a" * 64,
        product_name="Synthetic heater",
        quantity=1,
        location="Synthetic shelf",
        brand_raw=brand,
        brand_norm=brand.upper(),
        model_raw=model,
        model_norm=model,
        raw_row={"data_origin": "synthetic"},
        source_import=imported,
        source_row_number=1,
        created_by=user,
    )
    item.current_revision = stock
    item.save()
    return item, stock


def deliver(recall, target, **extra):
    publication = target if isinstance(target, RecallPublication) else publication_of(target)
    job = queue.enqueue(rescreen.KIND, rescreen_payload(publication), **extra)[0]
    lease = queue.claim("synthetic-t10", kinds=[rescreen.KIND])
    assert lease.job_id == job.pk
    rescreen.rescreen_revision(runner.JobContext(lease))
    job.refresh_from_db()
    assert job.status == "succeeded"
    return job


def test_amendment_invalidates_pending_and_exposes_system_reason(world):
    tenant, user, _, recall, old, _, _, case, proposal, historical = world
    rev = revision(recall, 2, remedy="Synthetic amended remedy")
    job = deliver(recall, rev, dedupe_key=rescreen_dedupe_key(publication_of(rev).pk))
    case.refresh_from_db()
    proposal.refresh_from_db()
    historical.refresh_from_db()
    assert case.version == 2 and case.last_screened_recall_revision_id == rev.pk
    assert case.last_candidate.created_by_id is None and case.last_candidate.system_job_id == job.pk
    assert proposal.status == "invalidated" and proposal.recall_revision_id == old.pk
    assert proposal.payload == {"synthetic": True} and proposal.digest == "d" * 64
    assert historical.actor_id == user.pk and historical.system_job_id is None
    assert RecallRevision.objects.filter(pk=old.pk).exists()
    events = timeline(case)
    assert events[-1]["actor"] == "System job" and events[-1]["system_job_id"] == str(job.pk)
    assert "Remedies" in events[-1]["metadata"]["changed_fields"]
    assert "Remedies" in events[-1]["metadata"]["reason"]
    assert events[-1]["metadata"]["previous_candidate_id"] != str(case.last_candidate_id)
    assert events[-1]["metadata"]["previous_revision_id"] == str(old.pk)
    assert AuditEvent.objects.filter(tenant=tenant, system_job=job).count() == 2
    assert not Approval.objects.exists()  # No system decision, hold, or invented verified actor.


@pytest.mark.parametrize("title,model", [("Synthetic Acme heater", None), ("Other notice", "OTHER")])
def test_weaker_or_missing_identifiers_reopen_without_clearing_hold_history(world, title, model):
    tenant, user, _, recall, _, _, stock, case, proposal, _ = world
    proposal.status = "approved"
    proposal.save()
    approval = Approval.objects.create(
        tenant=tenant,
        proposal=proposal,
        reviewer=user,
        decision="approve",
        reason="Synthetic decision",
        proposal_digest=proposal.digest,
        case_version=1,
    )
    hold = Hold.objects.create(
        tenant=tenant,
        case=case,
        proposal=proposal,
        inventory_revision=stock,
        quantity=1,
        location="Synthetic shelf",
        assigned_to=user,
        approved_by=user,
        approved_at=timezone.now(),
        status="acknowledged",
        acknowledged_at=timezone.now(),
    )
    ack = Acknowledgement.objects.create(
        tenant=tenant,
        hold=hold,
        actor=user,
        text="Synthetic physical action",
        occurred_at=timezone.now(),
        submission_key="synthetic",
    )
    case.status = "resolved"
    case.resolution = "action_completed"
    case.resolution_reason = "Synthetic closure"
    case.resolved_by = user
    case.resolved_at = timezone.now()
    case.save()
    hold_before = Hold.objects.values().get(pk=hold.pk)
    ack_before = Acknowledgement.objects.values().get(pk=ack.pk)
    rev = revision(recall, 2, title=title, model=model)
    deliver(recall, rev)
    case.refresh_from_db()
    proposal.refresh_from_db()
    assert case.status == "reopened" and case.version == 2 and not case.resolution
    assert case.last_candidate.kind in ("missing_identifiers", "unlisted_model")
    assert "clear" in timeline(case)[-1]["metadata"]["reason"]
    assert timeline(case)[-1]["metadata"]["previous_resolution"]["reason"] == "Synthetic closure"
    assert Hold.objects.values().get(pk=hold.pk) == hold_before
    assert Acknowledgement.objects.values().get(pk=ack.pk) == ack_before
    assert proposal.status == "approved" and Approval.objects.get().pk == approval.pk


def test_duplicates_out_of_order_and_unpublished_are_noops(world):
    _, _, _, recall, old, _, _, case, _, _ = world
    rev = revision(recall, 2)
    newer = revision(recall, 3, remedy="Synthetic latest")
    job = deliver(recall, newer, dedupe_key=rescreen_dedupe_key(publication_of(newer).pk))
    before = Case.objects.values().get(pk=case.pk)
    count = AuditEvent.objects.count()
    assert queue.enqueue(rescreen.KIND, job.payload, dedupe_key=job.dedupe_key) == (job, False)
    # Generations 1 and 2 are superseded no-ops; generation 3 was already screened for this case.
    outcomes = [deliver(recall, delivered).result["outcome"] for delivered in (old, rev, newer)]
    assert outcomes == ["superseded", "superseded", "screened"]
    assert Case.objects.values().get(pk=case.pk) == before
    assert AuditEvent.objects.count() == count


def test_bounded_batches_find_new_stock_and_leave_unrelated_records_unchanged(world):
    tenant, user, imported, recall, _, _, _, case, _, _ = world
    unrelated, _ = stock_item(tenant, user, imported, "unrelated", brand="Unrelated", model="OTHER")
    other_tenant = Tenant.objects.create(name="Synthetic other", slug="other")
    # Separate tenant's matching stock is screened with that tenant's attribution.
    other_import = InventoryImport.objects.create(
        tenant=other_tenant,
        submitted_by=user,
        file_name="synthetic.csv",
        file_size=0,
        file_sha256="b" * 64,
        source_bytes=b"",
        mapping={},
        mapping_sha256="c" * 64,
        status="committed",
    )
    new_item, _ = stock_item(other_tenant, user, other_import, "new-match")
    unrelated_before = InventoryItem.objects.values().get(pk=unrelated.pk)
    other_recall = Recall.objects.create(source="cpsc", external_id="other", recall_number="SYN-OTHER")
    other_rev = revision(other_recall, 1)
    other_case = Case.objects.create(
        tenant=tenant,
        inventory_item=case.inventory_item,
        recall=other_recall,
        opened_by=user,
        opened_reason="Synthetic other",
        last_candidate=case.last_candidate,
        last_screened_inventory_revision=case.last_screened_inventory_revision,
        last_screened_recall_revision=other_rev,
    )
    other_before = Case.objects.values().get(pk=other_case.pk)
    rev = revision(recall, 2)
    with patch.object(rescreen, "BATCH_SIZE", 1):
        first = deliver(recall, rev)
        outcomes = runner.run_until_idle(kinds=[rescreen.BATCH_KIND], limit=10)
    assert first.result["visited"] == 1 and len(outcomes) == 3
    assert all(outcome == "succeeded" for _, outcome in outcomes)
    assert all(j.result["visited"] <= 1 for j in Job.objects.all())
    assert (
        Candidate.objects.filter(
            tenant=other_tenant,
            inventory_revision__item=new_item,
            recall_revision=rev,
            created_by__isnull=True,
        ).count()
        == 1
    )
    assert not Candidate.objects.filter(inventory_revision__item=unrelated).exists()
    assert InventoryItem.objects.values().get(pk=unrelated.pk) == unrelated_before
    assert Case.objects.values().get(pk=other_case.pk) == other_before
    assert Case.objects.count() == 2  # No duplicate or automatically opened cases.


@pytest.mark.parametrize("failure", ["success_event", "completion_write", "expired", "lost"])
def test_failed_fence_rolls_back_business_audit_and_continuation(world, failure):
    _, _, _, recall, _, _, _, case, proposal, _ = world
    rev = revision(recall, 2)
    job = queue.enqueue(rescreen.KIND, rescreen_payload(publication_of(rev)))[0]
    lease = queue.claim("synthetic")
    ctx = runner.JobContext(lease)
    original_event = queue._event
    original_finish = queue._finish
    original_evaluate = rescreen.evaluate

    def event(row, kind, **kwargs):
        if failure == "success_event" and kind == JobEvent.Kind.SUCCEEDED:
            raise DatabaseError("synthetic success event failure")
        return original_event(row, kind, **kwargs)

    def finish(*args):
        if failure == "completion_write":
            raise DatabaseError("synthetic final job write failure")
        return original_finish(*args)

    def evaluate(*args):
        if failure == "expired":
            Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        if failure == "lost":
            lease.lost.set()
        return original_evaluate(*args)

    with (
        patch.object(rescreen, "BATCH_SIZE", 1),
        patch.object(queue, "_event", event),
        patch.object(queue, "_finish", finish),
        patch.object(rescreen, "evaluate", evaluate),
        pytest.raises((DatabaseError, queue.StaleLease)),
    ):
        rescreen.rescreen_revision(ctx)
    case.refresh_from_db()
    proposal.refresh_from_db()
    assert case.version == 1 and proposal.status == "pending_review"
    assert not Candidate.objects.filter(recall_revision=rev).exists()
    assert not AuditEvent.objects.filter(system_job=job).exists()
    assert Job.objects.count() == 1 and Job.objects.get().status == "leased" and not ctx.committed
    assert not JobEvent.objects.filter(kind="succeeded").exists()


def test_stale_reclaimed_lease_cannot_write(world):
    _, _, _, recall, _, _, _, case, _, _ = world
    rev = revision(recall, 2)
    queue.enqueue(rescreen.KIND, rescreen_payload(publication_of(rev)))
    stale = queue.claim("old")
    Job.objects.update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    current = queue.claim("new")
    with pytest.raises(queue.StaleLease):
        rescreen.rescreen_revision(runner.JobContext(stale))
    case.refresh_from_db()
    assert case.version == 1
    rescreen.rescreen_revision(runner.JobContext(current))
    case.refresh_from_db()
    assert case.version == 2


def test_bad_payload_and_user_scoped_jobs_do_not_mutate(world):
    tenant, user, _, recall, _, _, _, case, _, _ = world
    rev = revision(recall, 2)
    payload = rescreen_payload(publication_of(rev))
    for body, scope in [
        ({}, {}),
        ({**payload, "revision_id": str(uuid.uuid4())}, {}),
        ({**payload, "generation": 1}, {}),
        ({**payload, "generation": "2"}, {}),
        ({**payload, "publication_id": str(uuid.uuid4())}, {}),
        (payload, {"tenant": tenant, "actor": user}),
    ]:
        queue.enqueue(rescreen.KIND, body, **scope)
        assert runner.run_next("synthetic", kinds=[rescreen.KIND])[1] == "dead"
    case.refresh_from_db()
    assert case.version == 1


def test_system_events_keep_append_only_and_actor_constraints(world):
    tenant, user, _, recall, _, _, _, case, _, _ = world
    rev = revision(recall, 2)
    job = deliver(recall, rev)
    event = AuditEvent.objects.filter(system_job=job).first()
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("UPDATE audit_auditevent SET action = 'tampered' WHERE id = %s", [event.pk])
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM audit_auditevent WHERE id = %s", [event.pk])
    for actors in ({}, {"actor": user, "system_job": job}):
        with pytest.raises(IntegrityError), transaction.atomic():
            AuditEvent.objects.create(
                tenant=tenant, action="invalid", object_type="Case", object_id=case.pk, **actors
            )


def test_publication_only_change_does_not_reopen_resolved_case(world):
    _, user, _, recall, _, _, _, case, _, _ = world
    case.status = "resolved"
    case.resolution = "insufficient_evidence"
    case.resolution_reason = "Synthetic human conclusion; not a clearance"
    case.resolved_by = user
    case.resolved_at = timezone.now()
    case.save()
    revision(recall, 2)  # Same material content, different immutable revision/retrieval time.
    deliver(recall, recall.current_revision)
    case.refresh_from_db()
    assert case.status == "resolved" and case.resolution == "insufficient_evidence"
    assert timeline(case)[-1]["metadata"]["changed_fields"] == []
    assert "publication metadata only" in timeline(case)[-1]["metadata"]["reason"]
    assert case.last_screened_recall_revision_id == recall.current_revision_id
    assert case.last_candidate.created_at > recall.current_revision.retrieved_at


def test_archived_existing_case_is_still_reopened_for_material_amendment(world):
    _, _, _, recall, _, item, _, case, _, _ = world
    item.archived_at = timezone.now()
    item.save()
    case.status = "resolved"
    case.save()
    rev = revision(recall, 2, remedy="Synthetic changed remedy")
    deliver(recall, rev)
    case.refresh_from_db()
    assert case.status == "reopened" and case.version == 2


def test_concurrent_duplicate_deliveries_change_case_once(world):
    _, _, _, recall, _, _, _, case, _, _ = world
    rev = revision(recall, 2, remedy="Synthetic changed remedy")
    leases = []
    for _ in range(2):
        queue.enqueue(rescreen.KIND, rescreen_payload(publication_of(rev)))
        leases.append(queue.claim("synthetic"))

    def execute(lease):
        try:
            rescreen.rescreen_revision(runner.JobContext(lease))
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(execute, leases))
    case.refresh_from_db()
    assert case.version == 2
    assert AuditEvent.objects.filter(action="case.rescreened").count() == 1
    assert Candidate.objects.filter(recall_revision=rev).count() == 1
    assert Job.objects.filter(status="succeeded").count() == 2


def test_reversion_to_earlier_content_is_a_new_publication_that_rescreens(world):
    _, user, _, recall, old, _, _, case, first_proposal, _ = world
    b = revision(recall, 2, remedy="Synthetic B remedy")
    deliver(recall, b)
    case.refresh_from_db()
    assert case.last_screened_recall_revision_id == b.pk and case.version == 2
    first_proposal.refresh_from_db()
    assert first_proposal.status == "invalidated"
    # A human resolves the case and drafts against B, then the source reverts to A's content.
    second_proposal = Proposal.objects.create(
        tenant=case.tenant,
        case=case,
        type="internal_hold",
        payload={"synthetic": "B"},
        digest="e" * 64,
        case_version=2,
        inventory_revision=case.last_screened_inventory_revision,
        recall_revision=b,
        evidence_hashes=[],
        expires_at=timezone.now() + timedelta(hours=1),
        created_by=user,
    )
    Case.objects.filter(pk=case.pk).update(status="resolved", resolution="action_completed")
    reverted = make_current(recall, old)  # A -> B -> A reuses revision 1 as generation 3.
    assert (reverted.generation, reverted.revision_id, reverted.previous_revision_id) == (3, old.pk, b.pk)
    assert RecallRevision.objects.filter(recall=recall).count() == 2

    job = deliver(recall, reverted)
    case.refresh_from_db()
    second_proposal.refresh_from_db()
    assert job.result["outcome"] == "screened" and job.result["generation"] == 3
    assert case.last_screened_recall_revision_id == old.pk
    assert case.last_screened_publication_id == reverted.pk
    assert case.status == "reopened" and case.version == 3  # Remedies changed B -> A: material.
    assert second_proposal.status == "invalidated"
    event = timeline(case)[-1]["metadata"]
    assert (
        event["generation"] == 3
        and event["previous_generation"] == 2
        and "Remedies" in event["changed_fields"]
    )
    # Obsolete generations stay harmless after the revert, including the one that used revision A.
    before = Case.objects.values().get(pk=case.pk)
    for stale in RecallPublication.objects.filter(recall=recall, generation__lt=3):
        assert deliver(recall, stale).result["outcome"] == "superseded"
    assert Case.objects.values().get(pk=case.pk) == before
    assert RescreenFanout.objects.get(publication=reverted).completed_at is not None


def test_workspace_screening_completes_only_after_the_final_batch(world):
    tenant, user, imported, recall, _, _, _, _, _, _ = world
    other = Tenant.objects.create(name="Synthetic other workspace", slug="synthetic-other")
    other_import = InventoryImport.objects.create(
        tenant=other,
        submitted_by=user,
        file_name="synthetic.csv",
        file_size=0,
        file_sha256="b" * 64,
        source_bytes=b"",
        mapping={},
        mapping_sha256="c" * 64,
        status="committed",
    )
    stock_item(tenant, user, imported, "stock-2")
    stock_item(other, user, other_import, "other-1")
    rev = revision(recall, 2, remedy="Synthetic amended remedy", current=False)
    publication = publish(recall, rev, observed_at=timezone.now())  # As the feed does: with a root job.
    recall.save()
    with patch.object(rescreen, "BATCH_SIZE", 1):
        assert runner.run_until_idle(kinds=[rescreen.KIND]) == [(publication.rescreen_job_id, "succeeded")]
        first = Job.objects.get(pk=publication.rescreen_job_id)
        fanout = RescreenFanout.objects.get(publication=publication)
        assert first.result["fanout_complete"] is False and fanout.completed_at is None
        assert not WorkspaceRescreen.objects.filter(completed_at__isnull=False).exists()
        for workspace in (tenant, other):
            status = screening_status(workspace)
            assert status["pending_publications"] == 1 and status["behind_feed"] is True
            assert status["last_publication_rescreen_at"] is None
        runner.run_until_idle(kinds=[rescreen.BATCH_KIND], limit=10)
    fanout.refresh_from_db()
    assert fanout.completed_at is not None and fanout.items_visited == 3 and fanout.batches == 4
    shares = {s.tenant_id: s for s in WorkspaceRescreen.objects.filter(publication=publication)}
    assert shares[tenant.pk].items_visited == 2 and shares[other.pk].items_visited == 1
    assert all(s.completed_at == fanout.completed_at for s in shares.values())
    for workspace in (tenant, other):
        status = screening_status(workspace)
        assert status["pending_publications"] == 0 and status["behind_feed"] is False
        assert status["last_publication_rescreen_at"] == fanout.completed_at.isoformat()
