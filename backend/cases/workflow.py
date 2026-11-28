"""Evidence, proposal, approval, acknowledgement and closure (master guide §6.3, §6.4, T05).

Rules enforced here, never in the UI:
- Every mutation checks role, tenant scope and the caller's expected case version.
- Lock order is always case, then proposal or hold, so concurrent decisions serialize.
- A proposal's payload and digest never change. Any evidence, stock or notice change invalidates it.
- Approval records an application hold once. It does not claim, or imply, physical isolation.
- Physical action is acknowledged separately by the assigned operator.
"""

import hashlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied

from accounts.models import Membership, Role
from audit.services import record
from cases.models import (
    Acknowledgement,
    Approval,
    Case,
    CaseResolution,
    Evidence,
    EvidenceTask,
    Hold,
    Proposal,
)
from common.identifiers import canonical_sha256
from common.scoping import TenantContext, get_scoped_or_404, require_role
from notifications.models import Notification
from notifications.services import create_notification

PROPOSAL_TTL = timedelta(hours=24)
MAX_TEXT = 5000
CLOCK_SKEW = timedelta(minutes=2)


class WorkflowConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The case changed. Reload it and review again."
    default_code = "conflict"


class WorkflowInvalid(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The request is not valid for this case."
    default_code = "invalid_request"


class NotAssignee(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_detail = "Only the assigned member can do this."
    default_code = "not_assignee"


# --- helpers -----------------------------------------------------------------------------------------


def _lock_case(ctx: TenantContext, case_id) -> Case:
    return get_scoped_or_404(Case.objects.select_for_update(), ctx, case_id)


def _check_version(case: Case, expected_version) -> None:
    if expected_version != case.version:
        raise WorkflowConflict(
            f"The case is now at version {case.version}; you reviewed version {expected_version}. Reload it.",
            code="case_version_conflict",
        )


def _require_open_case(case: Case) -> None:
    if case.status == Case.Status.RESOLVED:
        raise WorkflowConflict("The case is resolved. Reopen it first.", code="case_resolved")


def _bump(case: Case, new_status: str | None = None) -> None:
    case.version += 1
    if new_status:
        case.status = new_status
    case.save(update_fields=["version", "status", "updated_at"])


def _text(value: str | None, field: str, limit: int = MAX_TEXT) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise WorkflowInvalid(f"{field} is required.")
    if len(cleaned) > limit:
        raise WorkflowInvalid(f"{field} must be at most {limit} characters.")
    return cleaned


def _not_future(value, field: str):
    if value is not None and value > timezone.now() + CLOCK_SKEW:
        raise WorkflowInvalid(f"{field} cannot be in the future.")
    return value


def _active_member(ctx: TenantContext, user_id, role: Role) -> Membership:
    membership = (
        Membership.objects.select_related("user")
        .filter(tenant_id=ctx.tenant.id, user_id=user_id, revoked_at__isnull=True, user__is_active=True)
        .first()
    )
    if membership is None or not membership.has_role(role):
        raise WorkflowInvalid(f"The assignee must be an active {role.label.lower()} in this workspace.")
    return membership


def _recheck_actor(ctx: TenantContext, role: Role) -> None:
    """Membership can be revoked between request start and the locked section; check again."""
    membership = Membership.objects.filter(
        tenant_id=ctx.tenant.id, user=ctx.user, revoked_at__isnull=True
    ).first()
    if membership is None or not membership.has_role(role):
        raise PermissionDenied("Your access changed. Reload the page.", code="no_active_membership")


def evidence_hashes(case: Case) -> list[dict]:
    return [
        {"id": str(e.id), "sha256": e.content_sha256}
        for e in Evidence.objects.filter(case=case).order_by("created_at", "id")
    ]


def _case_evidence_ids(case: Case, evidence_ids) -> list[str]:
    wanted = sorted({str(i) for i in evidence_ids or []})
    known = {h["id"] for h in evidence_hashes(case)}
    unknown = [i for i in wanted if i not in known]
    if unknown:
        raise WorkflowInvalid("Referenced evidence does not belong to this case.")
    return wanted


def _invalidate_pending(ctx, case: Case, reason: str, request_id: str) -> int:
    count = 0
    for proposal in Proposal.objects.select_for_update().filter(
        case=case, status=Proposal.Status.PENDING_REVIEW
    ):
        proposal.status = Proposal.Status.INVALIDATED
        proposal.status_reason = reason
        proposal.save(update_fields=["status", "status_reason", "updated_at"])
        record(
            ctx,
            "proposal.invalidated",
            proposal,
            case=case,
            metadata={"reason": reason},
            request_id=request_id,
        )
        count += 1
    return count


def _store_evidence(ctx, case, *, text, origin, origin_note, captured_at, task, request_id) -> Evidence:
    if origin not in Evidence.Origin.values:
        raise WorkflowInvalid("Choose where this evidence came from.")
    note = (origin_note or "").strip()[:500]
    if origin == Evidence.Origin.OTHER and not note:
        raise WorkflowInvalid("Explain the evidence origin when choosing Other.")
    text = _text(text, "Evidence text")
    evidence = Evidence.objects.create(
        tenant_id=ctx.tenant.id,
        case=case,
        text=text,
        content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        origin=origin,
        origin_note=note,
        captured_at=_not_future(captured_at, "Captured time") or timezone.now(),
        task=task,
        source_actor=ctx.user,
    )
    _bump(case)
    record(ctx, "evidence.added", evidence, case=case, metadata={"origin": origin}, request_id=request_id)
    _invalidate_pending(ctx, case, "Evidence changed after the proposal was drafted.", request_id)
    return evidence


# --- evidence ----------------------------------------------------------------------------------------


def add_evidence(
    ctx, case_id, *, text, origin, expected_version, origin_note="", captured_at=None, request_id=""
):
    require_role(ctx, Role.OPERATOR)
    with transaction.atomic():
        case = _lock_case(ctx, case_id)
        _require_open_case(case)
        _check_version(case, expected_version)
        return _store_evidence(
            ctx,
            case,
            text=text,
            origin=origin,
            origin_note=origin_note,
            captured_at=captured_at,
            task=None,
            request_id=request_id,
        )


def request_evidence(
    ctx, case_id, *, question, requested_fields, assignee_id, expected_version, due_at=None, request_id=""
) -> EvidenceTask:
    if ctx.has_role(Role.OPERATOR):
        pass
    elif ctx.has_role(Role.REVIEWER):
        require_role(ctx, Role.REVIEWER)
    else:
        raise PermissionDenied(
            "Requesting evidence needs the operator or reviewer role.", code="role_required"
        )
    with transaction.atomic():
        case = _lock_case(ctx, case_id)
        _require_open_case(case)
        _check_version(case, expected_version)
        fields = sorted(set(requested_fields or []))
        if not fields or any(f not in EvidenceTask.Field.values for f in fields):
            raise WorkflowInvalid("Choose at least one requested field from the allowed list.")
        assignee = _active_member(ctx, assignee_id, Role.OPERATOR).user
        task = EvidenceTask.objects.create(
            tenant_id=ctx.tenant.id,
            case=case,
            question=_text(question, "Question", 1000),
            requested_fields=fields,
            assignee=assignee,
            due_at=due_at,
            created_by=ctx.user,
        )
        new_status = Case.Status.NEEDS_EVIDENCE if case.status != Case.Status.ACTION_PENDING_ACK else None
        _bump(case, new_status)
        record(
            ctx,
            "evidence_task.created",
            task,
            case=case,
            metadata={"fields": fields, "assignee": assignee.email},
            request_id=request_id,
        )
        create_notification(
            tenant=ctx.tenant,
            recipient=assignee,
            actor=ctx.user,
            action=Notification.Action.TASK_ASSIGNED,
            case=case,
            task=task,
        )
        return task


def reply_to_task(
    ctx,
    task_id,
    *,
    text,
    expected_version,
    origin=Evidence.Origin.STOCK_CHECK,
    captured_at=None,
    request_id="",
) -> Evidence:
    require_role(ctx, Role.OPERATOR)
    with transaction.atomic():
        found = get_scoped_or_404(EvidenceTask.objects.all(), ctx, task_id)
        case = _lock_case(ctx, found.case_id)
        task = EvidenceTask.objects.select_for_update().get(pk=found.pk)
        if task.assignee_id != ctx.user.pk:
            raise NotAssignee("Only the assigned member can reply to this request.")
        if task.status != EvidenceTask.Status.OPEN:
            raise WorkflowConflict("This request was already answered.", code="task_not_open")
        _require_open_case(case)
        _check_version(case, expected_version)
        evidence = _store_evidence(
            ctx,
            case,
            text=text,
            origin=origin,
            origin_note="Reply to evidence request",
            captured_at=captured_at,
            task=task,
            request_id=request_id,
        )
        task.status = EvidenceTask.Status.ANSWERED
        task.answer = evidence
        task.answered_at = timezone.now()
        task.save(update_fields=["status", "answer", "answered_at", "updated_at"])
        record(ctx, "evidence_task.answered", task, case=case, request_id=request_id)
        create_notification(
            tenant=ctx.tenant,
            recipient=task.created_by,
            actor=ctx.user,
            action=Notification.Action.TASK_ANSWERED,
            case=case,
            task=task,
        )
        return evidence


# --- proposals and decisions -----------------------------------------------------------------------------


def draft_hold_proposal(
    ctx, case_id, *, reason, quantity, assignee_id, evidence_ids, expected_version, request_id=""
) -> Proposal:
    require_role(ctx, Role.REVIEWER)
    with transaction.atomic():
        case = _lock_case(ctx, case_id)
        _require_open_case(case)
        _check_version(case, expected_version)
        if Hold.objects.filter(case=case).exists():
            raise WorkflowConflict("This case already has a hold record.", code="hold_exists")
        if Proposal.objects.filter(case=case, status=Proposal.Status.PENDING_REVIEW).exists():
            raise WorkflowConflict(
                "A proposal is already pending review for this case.", code="proposal_pending"
            )

        item = case.inventory_item
        inventory_revision = item.current_revision
        recall_revision = case.recall.current_revision
        if (
            inventory_revision.pk != case.last_screened_inventory_revision_id
            or recall_revision.pk != case.last_screened_recall_revision_id
        ):
            raise WorkflowConflict(
                "Stock or notice changed since screening. Screen again first.", code="stale_candidate"
            )
        if not isinstance(quantity, int) or not 1 <= quantity <= inventory_revision.quantity:
            raise WorkflowInvalid(f"Quantity must be between 1 and {inventory_revision.quantity}.")
        supporting = _case_evidence_ids(case, evidence_ids)
        if not supporting:
            raise WorkflowInvalid("Select at least one piece of case evidence that supports the hold.")
        assignee = _active_member(ctx, assignee_id, Role.OPERATOR).user
        reason = _text(reason, "Reason", 1000)

        _bump(case, Case.Status.REVIEW_READY)
        hashes = evidence_hashes(case)
        payload = {
            "action": "record_internal_hold",
            "case_id": str(case.id),
            "inventory_item_id": str(item.id),
            "external_id": item.external_id,
            "inventory_revision_id": str(inventory_revision.id),
            "inventory_revision": inventory_revision.revision,
            "product_name": inventory_revision.product_name,
            "quantity": quantity,
            "location": inventory_revision.location,
            "recall_id": str(case.recall_id),
            "recall_number": case.recall.recall_number,
            "recall_revision_id": str(recall_revision.id),
            "recall_revision": recall_revision.revision,
            "candidate_kind": case.last_candidate.kind,
            "assignee_id": str(assignee.pk),
            "assignee_email": assignee.email,
            "supporting_evidence_ids": supporting,
            "reason": reason,
        }
        digest = canonical_sha256(
            {
                "type": Proposal.Type.INTERNAL_HOLD,
                "case_version": case.version,
                "payload": payload,
                "evidence": hashes,
            }
        )
        drafted_at = timezone.now()
        proposal = Proposal.objects.create(
            tenant_id=ctx.tenant.id,
            case=case,
            type=Proposal.Type.INTERNAL_HOLD,
            payload=payload,
            digest=digest,
            case_version=case.version,
            inventory_revision=inventory_revision,
            recall_revision=recall_revision,
            evidence_hashes=hashes,
            created_at=drafted_at,
            expires_at=drafted_at + PROPOSAL_TTL,  # One clock reading: the lifetime is exactly 24 hours.
            created_by=ctx.user,
        )
        record(
            ctx, "proposal.created", proposal, case=case, metadata={"digest": digest}, request_id=request_id
        )
        return proposal


def decide_proposal(
    ctx, proposal_id, *, decision, expected_version, proposal_digest, reason, request_id=""
) -> dict:
    """Approve or reject one exact proposal. Staleness is recorded even when the request is refused."""
    require_role(ctx, Role.REVIEWER)
    if decision not in Approval.Decision.values:
        raise WorkflowInvalid("Decision must be approve or reject.")
    reason = _text(reason, "Reason", 1000)
    failure = None
    result: dict = {}
    with transaction.atomic():
        found = get_scoped_or_404(Proposal.objects.all(), ctx, proposal_id)
        case = _lock_case(ctx, found.case_id)
        proposal = Proposal.objects.select_for_update().get(pk=found.pk)
        _recheck_actor(ctx, Role.REVIEWER)

        if proposal.status != Proposal.Status.PENDING_REVIEW:
            raise WorkflowConflict(
                f"This proposal is no longer pending (status: {proposal.get_status_display()}).",
                code="proposal_not_pending",
            )
        if proposal_digest != proposal.digest:
            raise WorkflowConflict(
                "The proposal you reviewed does not match the stored proposal.", code="digest_mismatch"
            )

        stale_reason = None
        if proposal.expires_at <= timezone.now():
            proposal.status = Proposal.Status.EXPIRED
            stale_reason = "The proposal expired after 24 hours."
        elif expected_version != case.version or proposal.case_version != case.version:
            stale_reason = "The case changed after the proposal was drafted."
        elif (
            case.inventory_item.current_revision_id != proposal.inventory_revision_id
            or case.recall.current_revision_id != proposal.recall_revision_id
        ):
            stale_reason = "The stock or notice revision changed after the proposal was drafted."
        elif evidence_hashes(case) != proposal.evidence_hashes:
            stale_reason = "The case evidence changed after the proposal was drafted."

        if stale_reason:
            if proposal.status != Proposal.Status.EXPIRED:
                proposal.status = Proposal.Status.INVALIDATED
            proposal.status_reason = stale_reason
            proposal.save(update_fields=["status", "status_reason", "updated_at"])
            record(
                ctx,
                f"proposal.{proposal.status}",
                proposal,
                case=case,
                metadata={"reason": stale_reason},
                request_id=request_id,
            )
            failure = WorkflowConflict(f"{stale_reason} Review a refreshed proposal.", code="stale_proposal")
        else:
            approval = Approval.objects.create(
                tenant_id=ctx.tenant.id,
                proposal=proposal,
                reviewer=ctx.user,
                decision=decision,
                reason=reason,
                proposal_digest=proposal.digest,
                case_version=case.version,
                self_review=proposal.created_by_id == ctx.user.pk,
                authenticated_at=ctx.user.last_login,
            )
            result["approval"] = approval
            if decision == Approval.Decision.REJECT:
                proposal.status = Proposal.Status.REJECTED
                proposal.status_reason = reason
                proposal.save(update_fields=["status", "status_reason", "updated_at"])
                record(ctx, "proposal.rejected", proposal, case=case, request_id=request_id)
            else:
                assignee = _active_member(ctx, proposal.payload["assignee_id"], Role.OPERATOR).user
                proposal.status = Proposal.Status.APPROVED
                proposal.save(update_fields=["status", "updated_at"])
                _bump(case, Case.Status.ACTION_PENDING_ACK)
                hold = Hold.objects.create(
                    tenant_id=ctx.tenant.id,
                    case=case,
                    proposal=proposal,
                    inventory_revision=proposal.inventory_revision,
                    quantity=proposal.payload["quantity"],
                    location=proposal.payload["location"],
                    assigned_to=assignee,
                    approved_by=ctx.user,
                    approved_at=approval.created_at,
                )
                result["hold"] = hold
                record(
                    ctx,
                    "proposal.approved",
                    proposal,
                    case=case,
                    metadata={"digest": proposal.digest},
                    request_id=request_id,
                )
                record(
                    ctx,
                    "hold.recorded",
                    hold,
                    case=case,
                    metadata={"quantity": hold.quantity, "physical_action": "not confirmed"},
                    request_id=request_id,
                )
    if failure:
        raise failure
    result["case"] = case
    result["proposal"] = proposal
    return result


# --- physical acknowledgement and closure -----------------------------------------------------------------


def acknowledge_hold(
    ctx, hold_id, *, text, occurred_at, evidence_ids, submission_key, request_id=""
) -> Acknowledgement:
    require_role(ctx, Role.OPERATOR)
    with transaction.atomic():
        found = get_scoped_or_404(Hold.objects.all(), ctx, hold_id)
        case = _lock_case(ctx, found.case_id)
        hold = Hold.objects.select_for_update().get(pk=found.pk)
        if hold.assigned_to_id != ctx.user.pk:
            raise NotAssignee("Only the operator assigned to this hold can acknowledge the physical action.")
        existing = Acknowledgement.objects.filter(
            hold=hold, actor=ctx.user, submission_key=submission_key
        ).first()
        if existing:
            return existing
        if hold.status == Hold.Status.ACKNOWLEDGED:
            raise WorkflowConflict(
                "The physical action was already acknowledged.", code="already_acknowledged"
            )
        if occurred_at is None:
            raise WorkflowInvalid("Say when the physical action happened.")
        acknowledgement = Acknowledgement.objects.create(
            tenant_id=ctx.tenant.id,
            hold=hold,
            actor=ctx.user,
            text=_text(text, "What happened", 2000),
            occurred_at=_not_future(occurred_at, "When it happened"),
            evidence_ids=_case_evidence_ids(case, evidence_ids),
            submission_key=submission_key,
        )
        hold.status = Hold.Status.ACKNOWLEDGED
        hold.acknowledged_at = acknowledgement.created_at
        hold.save(update_fields=["status", "acknowledged_at", "updated_at"])
        _bump(case)
        record(
            ctx,
            "hold.acknowledged",
            hold,
            case=case,
            metadata={"occurred_at": acknowledgement.occurred_at.isoformat()},
            request_id=request_id,
        )
        return acknowledgement


def close_case(ctx, case_id, *, resolution, reason, expected_version, evidence_ids=(), request_id="") -> Case:
    require_role(ctx, Role.REVIEWER)
    with transaction.atomic():
        case = _lock_case(ctx, case_id)
        _require_open_case(case)
        _check_version(case, expected_version)
        if resolution not in CaseResolution.values:
            raise WorkflowInvalid("Choose a resolution.")
        reason = _text(reason, "Reason", 2000)
        supporting = _case_evidence_ids(case, evidence_ids)
        hold = Hold.objects.filter(case=case).first()
        if resolution == CaseResolution.ACTION_COMPLETED:
            if hold is None or hold.status != Hold.Status.ACKNOWLEDGED:
                raise WorkflowConflict(
                    "An acknowledged physical action is required before closing as action completed.",
                    code="acknowledgement_required",
                )
        elif hold is not None:
            raise WorkflowConflict(
                "A hold is recorded; close as action completed after acknowledgement.", code="hold_exists"
            )
        _invalidate_pending(ctx, case, "The case was closed.", request_id)
        case.resolution = resolution
        case.resolution_reason = reason
        case.resolved_by = ctx.user
        case.resolved_at = timezone.now()
        case.save(
            update_fields=["resolution", "resolution_reason", "resolved_by", "resolved_at", "updated_at"]
        )
        _bump(case, Case.Status.RESOLVED)
        record(
            ctx,
            "case.closed",
            case,
            case=case,
            metadata={"resolution": resolution, "evidence_ids": supporting},
            request_id=request_id,
        )
        return case


def reopen_case(ctx, case_id, *, reason, expected_version, request_id="") -> Case:
    require_role(ctx, Role.REVIEWER)
    with transaction.atomic():
        case = _lock_case(ctx, case_id)
        _check_version(case, expected_version)
        if case.status != Case.Status.RESOLVED:
            raise WorkflowConflict("Only a resolved case can be reopened.", code="invalid_transition")
        reason = _text(reason, "Reason", 2000)
        previous = case.resolution
        case.resolution = ""
        case.resolution_reason = ""
        case.resolved_by = None
        case.resolved_at = None
        case.save(
            update_fields=["resolution", "resolution_reason", "resolved_by", "resolved_at", "updated_at"]
        )
        _bump(case, Case.Status.REOPENED)
        record(
            ctx,
            "case.reopened",
            case,
            case=case,
            metadata={"previous_resolution": previous, "reason": reason},
            request_id=request_id,
        )
        return case
