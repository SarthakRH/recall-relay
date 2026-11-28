"""Case payloads shared by the case endpoints (master guide §7.3, §10.1).

The detail payload lists what exists and which actions the caller's roles allow. The
`available_actions` list is a display hint only; every action is enforced again on the server.
"""

from accounts.models import Membership, Role
from audit.models import AuditEvent
from cases.models import (
    Acknowledgement,
    Candidate,
    Case,
    CaseResolution,
    Evidence,
    EvidenceTask,
    Hold,
    Proposal,
)
from common.scoping import TenantContext

KIND_LABELS = dict(Candidate.Kind.choices)


def candidate_payload(candidate: Candidate) -> dict:
    return {
        "id": str(candidate.id),
        "kind": candidate.kind,
        "kind_label": KIND_LABELS[candidate.kind],
        "rule_version": candidate.rule_version,
        "reasons": candidate.reasons,
        "created_at": candidate.created_at.isoformat(),
    }


def stock_payload(revision, *, is_current: bool) -> dict:
    return {
        "item_id": str(revision.item_id),
        "external_id": revision.item.external_id,
        "revision": revision.revision,
        "is_current": is_current,
        "data_origin": (revision.raw_row or {}).get("data_origin"),
        "product_name": revision.product_name,
        "quantity": revision.quantity,
        "location": revision.location,
        "identifiers": {
            "brand": revision.brand_raw,
            "model": revision.model_raw,
            "alternate_model": revision.alternate_model_raw,
            "upc": revision.upc_raw,
            "sku": revision.sku_raw,
            "serial": revision.serial_raw,
            "date_code": revision.date_code_raw,
            "lot_code": revision.lot_code_raw,
        },
        "observed_at": revision.observed_at_raw,
        "source": {
            "import_id": str(revision.source_import_id),
            "file_name": revision.source_import.file_name,
            "row_number": revision.source_row_number,
        },
    }


def notice_provenance(revision, publication=None) -> dict:
    """Where this immutable revision came from, and when its publication was observed.

    `revision_retrieved_at` is the revision's own first retrieval and never changes. Publication
    times come only from `publication`, the one the case was screened against, so an older
    screened revision is never shown with a newer, unrelated publication's times. A revision
    reused by a later publication (A -> B -> A) keeps its old retrieval time; the publication
    supplies the newer observation.
    """
    response = revision.feed_response
    if publication is not None and publication.revision_id != revision.id:
        publication = None  # Not the publication this revision was screened under.
    recall = revision.recall
    is_current_publication = publication is not None and recall.current_publication_id == publication.id
    if response is None:
        kind = "saved_fixture"
        note = (
            f"Saved fixture ({revision.payload_label}), loaded from a stored file; not live monitoring. "
            "Coverage may be incomplete."
        )
        feed = None
    else:
        kind = "feed_response"
        window = (
            response.window_start.isoformat()
            if response.window_start == response.window_end
            else f"{response.window_start.isoformat()} to {response.window_end.isoformat()}"
        )
        note = (
            f"Read from a stored {recall.get_source_display()} feed response for the publish-date window "
            f"{window}, retrieved {response.retrieved_at.isoformat(timespec='seconds')}. Feed coverage is "
            "limited to the windows fetched; it is not complete history and does not guarantee live "
            "monitoring."
        )
        feed = {
            "response_id": str(response.id),
            "run_id": str(response.run_id),
            "window_start": response.window_start.isoformat(),
            "window_end": response.window_end.isoformat(),
            "request_url": response.request_url,
            "http_status": response.http_status,
            "retrieved_at": response.retrieved_at.isoformat(),
            "payload_sha256": response.payload_sha256,
        }
    return {
        "kind": kind,
        "revision_retrieved_at": revision.retrieved_at.isoformat(),
        "feed_response": feed,
        "publication": None
        if publication is None
        else {
            "id": str(publication.id),
            "generation": publication.generation,
            "observed_at": publication.observed_at.isoformat(),
            "is_current": is_current_publication,
            # The latest repeat observation belongs to the current publication only.
            "latest_observed_at": _iso(recall.current_observed_at) if is_current_publication else None,
        },
        "note": note,
    }


def notice_payload(revision, *, is_current: bool, publication=None) -> dict:
    record = revision.original_record
    provenance = notice_provenance(revision, publication)
    return {
        "recall_id": str(revision.recall_id),
        "source": revision.recall.get_source_display(),
        "recall_number": revision.recall.recall_number,
        "revision": revision.revision,
        "is_current": is_current,
        "title": revision.title,
        "description": revision.description,
        "product_names": [(p or {}).get("Name") or "" for p in record.get("Products") or []],
        "hazards": [(h or {}).get("Name") or "" for h in record.get("Hazards") or []],
        "remedies": [(r or {}).get("Name") or "" for r in record.get("Remedies") or []],
        "notice_url": revision.notice_url,
        "recall_date": revision.recall_date.isoformat() if revision.recall_date else None,
        "last_publish_date": revision.last_publish_date.isoformat() if revision.last_publish_date else None,
        "retrieved_at": revision.retrieved_at.isoformat(),
        "retrieval_url": revision.source_url,
        "payload_sha256": revision.payload_sha256,
        "coverage_note": provenance["note"],
        "provenance": provenance,
        "identifiers": [
            {
                "id": str(i.id),
                "kind": i.kind,
                "value": i.value_raw,
                "source_field": i.source_field,
                "span": [i.span_start, i.span_end],
                "quote": i.quote,
                "qualifier": i.qualifier,
                "range_wording": i.range_wording,
            }
            for i in revision.identifiers.order_by("source_field", "span_start")
        ],
    }


def _is_stale(case: Case) -> bool:
    return (
        case.inventory_item.current_revision_id != case.last_screened_inventory_revision_id
        or case.recall.current_revision_id != case.last_screened_recall_revision_id
    )


def case_summary(case: Case) -> dict:
    revision = case.last_screened_inventory_revision
    return {
        "id": str(case.id),
        "status": case.status,
        "status_label": case.get_status_display(),
        "version": case.version,
        "kind": case.last_candidate.kind,
        "kind_label": KIND_LABELS[case.last_candidate.kind],
        "external_id": case.inventory_item.external_id,
        "product_name": revision.product_name,
        "recall_number": case.recall.recall_number,
        "notice_title": case.last_screened_recall_revision.title,
        "stale": _is_stale(case),
        "created_at": case.created_at.isoformat(),
        "updated_at": case.updated_at.isoformat(),
    }


def _iso(value):
    return value.isoformat() if value else None


def _photo_summary(evidence: Evidence) -> dict | None:
    """Photo evidence: hashes and processing version only; content is fetched through its own route."""
    if evidence.kind != "photo":
        return None
    snapshot = evidence.photo_provenance
    return {
        "photo_id": snapshot.get("photo_id"),
        "media_type": snapshot.get("media_type"),
        "original_sha256": snapshot.get("original_sha256"),
        "derivative_sha256": snapshot.get("derivative_sha256"),
        "pipeline_version": (snapshot.get("transformation") or {}).get("pipeline_version"),
    }


def evidence_payload(evidence: Evidence) -> dict:
    return {
        "id": str(evidence.id),
        "text": evidence.text,
        "content_sha256": evidence.content_sha256,
        "origin": evidence.origin,
        "origin_label": evidence.get_origin_display(),
        "origin_note": evidence.origin_note,
        "captured_at": _iso(evidence.captured_at),
        "task_id": str(evidence.task_id) if evidence.task_id else None,
        "source_actor": evidence.source_actor.email,
        "verification_status": evidence.verification_status,
        "kind": evidence.kind,
        "photo": _photo_summary(evidence),
        "created_at": _iso(evidence.created_at),
    }


def task_payload(task: EvidenceTask, user) -> dict:
    return {
        "id": str(task.id),
        "question": task.question,
        "requested_fields": task.requested_fields,
        "assignee": {"id": str(task.assignee_id), "email": task.assignee.email},
        "assigned_to_me": task.assignee_id == user.pk,
        "status": task.status,
        "due_at": _iso(task.due_at),
        "answer_evidence_id": str(task.answer_id) if task.answer_id else None,
        "created_by": task.created_by.email,
        "created_at": _iso(task.created_at),
    }


def proposal_payload(proposal: Proposal) -> dict:
    approval = getattr(proposal, "approval", None)
    return {
        "id": str(proposal.id),
        "type": proposal.type,
        "status": proposal.status,
        "status_label": proposal.get_status_display(),
        "status_reason": proposal.status_reason,
        "payload": proposal.payload,
        "digest": proposal.digest,
        "case_version": proposal.case_version,
        "evidence_hashes": proposal.evidence_hashes,
        "expires_at": _iso(proposal.expires_at),
        "created_by": proposal.created_by.email,
        "created_at": _iso(proposal.created_at),
        "decision": None
        if approval is None
        else {
            "decision": approval.decision,
            "reviewer": approval.reviewer.email,
            "reason": approval.reason,
            "self_review": approval.self_review,
            "created_at": _iso(approval.created_at),
        },
    }


def hold_payload(hold: Hold) -> dict:
    acknowledgements = list(hold.acknowledgements.select_related("actor").order_by("created_at"))
    return {
        "id": str(hold.id),
        "proposal_id": str(hold.proposal_id),
        "status": hold.status,
        "status_label": hold.get_status_display(),
        "application_record": "recorded",
        "physical_action": "acknowledged" if hold.status == Hold.Status.ACKNOWLEDGED else "not_confirmed",
        "quantity": hold.quantity,
        "location": hold.location,
        "assigned_to": {"id": str(hold.assigned_to_id), "email": hold.assigned_to.email},
        "approved_by": hold.approved_by.email,
        "approved_at": _iso(hold.approved_at),
        "acknowledged_at": _iso(hold.acknowledged_at),
        "acknowledgements": [acknowledgement_payload(a) for a in acknowledgements],
    }


def acknowledgement_payload(acknowledgement: Acknowledgement) -> dict:
    return {
        "id": str(acknowledgement.id),
        "actor": acknowledgement.actor.email,
        "text": acknowledgement.text,
        "occurred_at": _iso(acknowledgement.occurred_at),
        "evidence_ids": acknowledgement.evidence_ids,
        "created_at": _iso(acknowledgement.created_at),
    }


def timeline(case: Case) -> list[dict]:
    events = AuditEvent.objects.filter(case=case).select_related("actor").order_by("sequence")
    return [
        {
            "id": str(event.id),
            "action": event.action,
            "actor": event.actor.email if event.actor_id else "System job",
            "actor_type": "user" if event.actor_id else "system_job",
            "system_job_id": str(event.system_job_id) if event.system_job_id else None,
            "object_type": event.object_type,
            "object_id": str(event.object_id),
            "sequence": event.sequence,
            "case_version": event.case_version,
            "metadata": event.metadata,
            "created_at": _iso(event.created_at),
        }
        for event in events
    ]


def _available_actions(
    ctx: TenantContext, case: Case, hold: Hold | None, pending: Proposal | None
) -> list[str]:
    roles = {r for r in (Role.OPERATOR, Role.REVIEWER) if ctx.has_role(r)}
    if case.status == Case.Status.RESOLVED:
        return ["reopen"] if Role.REVIEWER in roles else []
    actions = []
    if Role.OPERATOR in roles:
        actions.append("add_evidence")
    if roles:
        actions.append("request_evidence")
    if Role.REVIEWER in roles:
        if hold is None and pending is None:
            actions.append("draft_hold")
        if pending is not None:
            actions.append("decide_proposal")
        actions.append("close")
    if hold is not None and hold.status == Hold.Status.RECORDED and hold.assigned_to_id == ctx.user.pk:
        actions.append("acknowledge")
    return actions


def case_detail(ctx: TenantContext, case: Case) -> dict:
    screened_stock = case.last_screened_inventory_revision
    screened_notice = case.last_screened_recall_revision
    proposals = list(
        case.proposals.select_related("created_by", "approval__reviewer").order_by("-created_at", "-id")
    )
    hold = case.holds.select_related("assigned_to", "approved_by").first()
    pending = next((p for p in proposals if p.status == Proposal.Status.PENDING_REVIEW), None)
    operators = (
        Membership.objects.select_related("user")
        .filter(tenant_id=ctx.tenant.id, revoked_at__isnull=True, is_operator=True, user__is_active=True)
        .order_by("user__email")
    )
    return {
        **case_summary(case),
        "opened_reason": case.opened_reason,
        "opened_by": case.opened_by.email,
        "tenant_mode": ctx.tenant.mode,
        "candidate": candidate_payload(case.last_candidate),
        "stock": stock_payload(
            screened_stock, is_current=case.inventory_item.current_revision_id == screened_stock.id
        ),
        "notice": notice_payload(
            screened_notice,
            is_current=case.recall.current_revision_id == screened_notice.id,
            publication=case.last_screened_publication,
        ),
        "resolution": None
        if not case.resolution
        else {
            "resolution": case.resolution,
            "label": CaseResolution(case.resolution).label,
            "reason": case.resolution_reason,
            "resolved_by": case.resolved_by.email if case.resolved_by else None,
            "resolved_at": _iso(case.resolved_at),
        },
        "evidence": [
            evidence_payload(e)
            for e in case.evidence.select_related("source_actor").order_by("created_at", "id")
        ],
        "tasks": [
            task_payload(t, ctx.user)
            for t in case.tasks.select_related("assignee", "created_by").order_by("created_at", "id")
        ],
        "proposals": [proposal_payload(p) for p in proposals],
        "hold": hold_payload(hold) if hold else None,
        "timeline": timeline(case),
        "assignable_operators": [{"id": str(m.user_id), "email": m.user.email} for m in operators],
        "my_roles": ctx.membership.roles,
        "available_actions": _available_actions(ctx, case, hold, pending),
    }
