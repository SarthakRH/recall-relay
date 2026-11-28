"""T05 workflow rules against real PostgreSQL (master guide §6.3, §6.4, T05 verification)."""

from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from audit.models import AuditEvent
from cases.models import Approval, Case, Evidence, EvidenceTask, Hold, Proposal
from cases.workflow import (
    NotAssignee,
    WorkflowConflict,
    WorkflowInvalid,
    acknowledge_hold,
    add_evidence,
    close_case,
    decide_proposal,
    draft_hold_proposal,
    reopen_case,
    reply_to_task,
    request_evidence,
)
from common.models import ImmutableRowError
from inventory.models import InventoryItem, InventoryRevision
from tests.t05 import ctx_for, exact_case, pending_proposal, refreshed, with_evidence

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(tenant_a):
    return exact_case(tenant_a, verified=True)


def approve(world, proposal, *, reviewer=None, version=None, digest=None):
    case = refreshed(world["case"])
    return decide_proposal(
        reviewer or world["reviewer"],
        proposal.id,
        decision="approve",
        expected_version=case.version if version is None else version,
        proposal_digest=digest or proposal.digest,
        reason="Evidence matches the notice.",
    )


def stock_snapshot():
    return (
        InventoryRevision.objects.count(),
        list(InventoryItem.objects.order_by("external_id").values_list("external_id", "current_revision_id")),
        list(InventoryRevision.objects.order_by("id").values_list("id", "quantity", "location")),
    )


# --- evidence tasks -------------------------------------------------------------------------------------


def test_evidence_task_round_trip(world):
    case = refreshed(world["case"])
    task = request_evidence(
        world["reviewer"],
        case.id,
        question="Photograph and transcribe the underside label.",
        requested_fields=["model", "serial"],
        assignee_id=world["operator"].user.pk,
        expected_version=case.version,
    )
    case = refreshed(case)
    assert case.status == Case.Status.NEEDS_EVIDENCE

    evidence = reply_to_task(
        world["operator"], task.id, text="Label reads H7131, serial 22A-0098.", expected_version=case.version
    )

    task.refresh_from_db()
    assert task.status == EvidenceTask.Status.ANSWERED and task.answer == evidence
    assert evidence.task == task and evidence.origin == Evidence.Origin.STOCK_CHECK
    with pytest.raises(WorkflowConflict, match="already answered"):
        reply_to_task(world["operator"], task.id, text="Again", expected_version=refreshed(case).version)


def test_only_the_assignee_can_reply_and_assignee_must_be_an_operator(world, tenant_a):
    case = refreshed(world["case"])
    with pytest.raises(WorkflowInvalid, match="active operator"):
        request_evidence(
            world["reviewer"],
            case.id,
            question="q",
            requested_fields=["model"],
            assignee_id=world["reviewer"].user.pk,
            expected_version=case.version,
        )
    task = request_evidence(
        world["reviewer"],
        case.id,
        question="q",
        requested_fields=["model"],
        assignee_id=world["operator"].user.pk,
        expected_version=case.version,
    )
    other_operator = ctx_for(tenant_a, "other-op@a.test", operator=True)

    with pytest.raises(NotAssignee):
        reply_to_task(other_operator, task.id, text="Not mine", expected_version=refreshed(case).version)


def test_stale_expected_version_is_refused(world):
    case = refreshed(world["case"])
    with_evidence(world)

    with pytest.raises(WorkflowConflict) as caught:
        add_evidence(
            world["operator"],
            case.id,
            text="Second note",
            origin="stock_check",
            expected_version=case.version,
        )
    assert caught.value.get_codes() == "case_version_conflict"


# --- proposals ------------------------------------------------------------------------------------------


def test_proposal_is_digest_bound_and_moves_case_to_review(world):
    proposal, evidence = pending_proposal(world)
    case = refreshed(world["case"])

    assert proposal.status == Proposal.Status.PENDING_REVIEW
    assert case.status == Case.Status.REVIEW_READY and proposal.case_version == case.version
    assert proposal.payload["supporting_evidence_ids"] == [str(evidence.id)]
    assert proposal.payload["quantity"] == 4 and proposal.payload["external_id"] == "0004170"
    assert len(proposal.digest) == 64
    assert proposal.expires_at - proposal.created_at == timedelta(hours=24)


def test_proposal_requires_evidence_and_valid_quantity(world):
    evidence = with_evidence(world)
    case = refreshed(world["case"])
    base = {"reason": "r", "assignee_id": world["operator"].user.pk, "expected_version": case.version}

    with pytest.raises(WorkflowInvalid, match="evidence"):
        draft_hold_proposal(world["reviewer"], case.id, quantity=1, evidence_ids=[], **base)
    with pytest.raises(WorkflowInvalid, match="between 1 and 4"):
        draft_hold_proposal(world["reviewer"], case.id, quantity=5, evidence_ids=[str(evidence.id)], **base)


def test_changed_evidence_invalidates_the_old_proposal(world):
    proposal, _ = pending_proposal(world)
    with_evidence(world, text="Supplier says this batch may be model H7113 instead.")

    proposal.refresh_from_db()
    assert proposal.status == Proposal.Status.INVALIDATED
    assert "Evidence changed" in proposal.status_reason
    with pytest.raises(WorkflowConflict) as caught:
        approve(world, proposal)
    assert caught.value.get_codes() == "proposal_not_pending"
    assert Hold.objects.count() == 0


def test_stale_version_at_approval_is_refused_and_the_invalidation_is_kept(world):
    proposal, _ = pending_proposal(world)
    case = refreshed(world["case"])

    with pytest.raises(WorkflowConflict) as caught:
        approve(world, proposal, version=case.version - 1)

    assert caught.value.get_codes() == "stale_proposal"
    proposal.refresh_from_db()
    assert proposal.status == Proposal.Status.INVALIDATED  # Persisted although the request failed.
    assert AuditEvent.objects.filter(action="proposal.invalidated", object_id=proposal.id).count() == 1
    assert Hold.objects.count() == 0


def test_expired_proposal_cannot_be_approved(world):
    proposal, _ = pending_proposal(world)
    Proposal.objects.filter(pk=proposal.pk).update(expires_at=timezone.now() - timedelta(seconds=1))

    with pytest.raises(WorkflowConflict, match="expired"):
        approve(world, proposal)
    proposal.refresh_from_db()
    assert proposal.status == Proposal.Status.EXPIRED


def test_changed_stock_revision_invalidates_at_approval(world):
    proposal, _ = pending_proposal(world)
    item = InventoryItem.objects.get(external_id="0004170")
    template = item.current_revision
    newer = InventoryRevision.objects.create(
        tenant=template.tenant,
        item=item,
        revision=2,
        content_hash="n" * 64,
        product_name=template.product_name,
        quantity=2,
        location=template.location,
        raw_row=template.raw_row,
        source_import=template.source_import,
        source_row_number=template.source_row_number,
        created_by=template.created_by,
    )
    item.current_revision = newer
    item.save()

    with pytest.raises(WorkflowConflict, match="stock or notice revision changed"):
        approve(world, proposal)
    assert Hold.objects.count() == 0


def test_digest_mismatch_is_refused_without_changing_the_proposal(world):
    proposal, _ = pending_proposal(world)

    with pytest.raises(WorkflowConflict) as caught:
        approve(world, proposal, digest="0" * 64)
    assert caught.value.get_codes() == "digest_mismatch"
    proposal.refresh_from_db()
    assert proposal.status == Proposal.Status.PENDING_REVIEW


# --- decisions, holds and acknowledgement ------------------------------------------------------------------


def test_rejection_leaves_stock_unchanged_and_creates_no_hold(world):
    proposal, _ = pending_proposal(world)
    before = stock_snapshot()
    version_before = refreshed(world["case"]).version

    decide_proposal(
        world["reviewer"],
        proposal.id,
        decision="reject",
        expected_version=version_before,
        proposal_digest=proposal.digest,
        reason="Label photo is unreadable.",
    )

    proposal.refresh_from_db()
    case = refreshed(world["case"])
    assert proposal.status == Proposal.Status.REJECTED
    assert Hold.objects.count() == 0
    assert stock_snapshot() == before
    assert case.status == Case.Status.REVIEW_READY and case.version == version_before
    assert Approval.objects.get(proposal=proposal).decision == "reject"


def test_approval_records_one_application_hold_but_no_physical_acknowledgement(world):
    proposal, _ = pending_proposal(world)
    before = stock_snapshot()

    result = approve(world, proposal)

    hold = result["hold"]
    case = refreshed(world["case"])
    assert hold.status == Hold.Status.RECORDED and hold.acknowledged_at is None
    assert hold.quantity == 4 and hold.assigned_to == world["operator"].user
    assert hold.acknowledgements.count() == 0
    assert case.status == Case.Status.ACTION_PENDING_ACK
    assert stock_snapshot() == before  # An application record; stock rows are untouched.
    for resolution in ("action_completed", "insufficient_evidence"):
        with pytest.raises(WorkflowConflict):
            close_case(
                world["reviewer"],
                case.id,
                resolution=resolution,
                reason="Try to close",
                expected_version=case.version,
            )


def test_physical_acknowledgement_is_separate_assigned_and_once(world, tenant_a):
    proposal, evidence = pending_proposal(world)
    hold = approve(world, proposal)["hold"]
    other_operator = ctx_for(tenant_a, "other-op@a.test", operator=True)
    occurred = timezone.now() - timedelta(minutes=5)

    with pytest.raises(NotAssignee):
        acknowledge_hold(
            other_operator,
            hold.id,
            text="I moved it",
            occurred_at=occurred,
            evidence_ids=[],
            submission_key="k-other-0001",
        )
    with pytest.raises(PermissionDenied):
        acknowledge_hold(
            world["reviewer"],
            hold.id,
            text="Reviewer cannot",
            occurred_at=occurred,
            evidence_ids=[],
            submission_key="k-rev-0001",
        )
    with pytest.raises(WorkflowInvalid, match="future"):
        acknowledge_hold(
            world["operator"],
            hold.id,
            text="Moved",
            occurred_at=timezone.now() + timedelta(hours=1),
            evidence_ids=[],
            submission_key="k-future-01",
        )

    first = acknowledge_hold(
        world["operator"],
        hold.id,
        text="Moved 4 units to quarantine cage Q1.",
        occurred_at=occurred,
        evidence_ids=[str(evidence.id)],
        submission_key="k-ack-00001",
    )
    replay = acknowledge_hold(
        world["operator"],
        hold.id,
        text="Moved 4 units to quarantine cage Q1.",
        occurred_at=occurred,
        evidence_ids=[str(evidence.id)],
        submission_key="k-ack-00001",
    )

    assert replay.pk == first.pk
    hold.refresh_from_db()
    assert hold.status == Hold.Status.ACKNOWLEDGED and hold.acknowledgements.count() == 1
    with pytest.raises(WorkflowConflict, match="already acknowledged"):
        acknowledge_hold(
            world["operator"],
            hold.id,
            text="Again",
            occurred_at=occurred,
            evidence_ids=[],
            submission_key="k-ack-00002",
        )


def test_complete_flow_close_reopen_and_timeline(world):
    proposal, _ = pending_proposal(world)
    hold = approve(world, proposal)["hold"]
    acknowledge_hold(
        world["operator"],
        hold.id,
        text="Isolated 4 units in cage Q1.",
        occurred_at=timezone.now() - timedelta(minutes=1),
        evidence_ids=[],
        submission_key="k-ack-00003",
    )
    case = refreshed(world["case"])

    close_case(
        world["reviewer"],
        case.id,
        resolution="action_completed",
        reason="Hold recorded and isolation acknowledged.",
        expected_version=case.version,
    )
    case = refreshed(case)
    assert case.status == Case.Status.RESOLVED and case.resolution == "action_completed"
    with pytest.raises(WorkflowConflict, match="resolved"):
        add_evidence(
            world["operator"], case.id, text="late", origin="stock_check", expected_version=case.version
        )

    reopen_case(
        world["reviewer"], case.id, reason="Supplier issued a correction.", expected_version=case.version
    )
    case = refreshed(case)
    assert case.status == Case.Status.REOPENED and case.resolution == ""

    actions = list(AuditEvent.objects.filter(case=case).order_by("sequence").values_list("action", flat=True))
    assert actions == [
        "case.opened",
        "evidence.added",
        "proposal.created",
        "proposal.approved",
        "hold.recorded",
        "hold.acknowledged",
        "case.closed",
        "case.reopened",
    ]
    versions = list(
        AuditEvent.objects.filter(case=case).order_by("sequence").values_list("case_version", flat=True)
    )
    assert versions == sorted(versions)


def test_self_review_is_recorded(world):
    proposal, _ = pending_proposal(world)
    approval = approve(world, proposal)["approval"]

    assert approval.self_review is True  # The same reviewer drafted and approved; the UI labels this.


def test_revoked_reviewer_cannot_decide(world):
    proposal, _ = pending_proposal(world)
    world["reviewer"].membership.revoked_at = timezone.now()
    world["reviewer"].membership.save()

    with pytest.raises(PermissionDenied):
        approve(world, proposal)
    assert Hold.objects.count() == 0


def test_role_boundaries(world):
    proposal, evidence = pending_proposal(world)
    case = refreshed(world["case"])

    with pytest.raises(PermissionDenied):
        add_evidence(
            world["reviewer"], case.id, text="x", origin="stock_check", expected_version=case.version
        )
    with pytest.raises(PermissionDenied):
        decide_proposal(
            world["operator"],
            proposal.id,
            decision="approve",
            expected_version=case.version,
            proposal_digest=proposal.digest,
            reason="Operators cannot approve",
        )
    with pytest.raises(PermissionDenied):
        close_case(
            world["operator"], case.id, resolution="not_applicable", reason="x", expected_version=case.version
        )


def test_audit_events_are_append_only_in_the_database(world):
    event = AuditEvent.objects.first()

    with pytest.raises(ImmutableRowError):
        event.save()
    with pytest.raises(Exception, match="append-only"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("UPDATE audit_auditevent SET action = 'tampered' WHERE id = %s", [event.id])
    with pytest.raises(Exception, match="append-only"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM audit_auditevent WHERE id = %s", [event.id])


def test_audit_sequence_is_database_assigned_and_increasing(world):
    """Events written within the same millisecond still have a total order."""
    proposal, _ = pending_proposal(world)
    approve(world, proposal)  # Writes proposal.approved and hold.recorded in one transaction.

    events = list(AuditEvent.objects.filter(case=world["case"]).order_by("sequence"))
    sequences = [e.sequence for e in events]
    assert all(isinstance(n, int) for n in sequences)
    assert sequences == sorted(set(sequences))
    assert [e.action for e in events][-2:] == ["proposal.approved", "hold.recorded"]
