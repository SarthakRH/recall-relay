"""Screening and case services. Role and tenant scope are checked at this boundary."""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from accounts.models import Role
from audit.services import record
from cases.models import Candidate, Case
from common.scoping import TenantContext, get_scoped_or_404, require_role
from inventory.models import InventoryItem
from inventory.selectors import active_items
from recalls.matching import NO_MATCH_WORDING, RULE_VERSION, InventoryFacts, evaluate
from recalls.selectors import current_revisions, notice_facts


class CandidateOutdated(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "This candidate is based on an outdated inventory or notice revision. Screen again."
    default_code = "stale_candidate"


class ReasonRequired(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "A reason is required to open a case."
    default_code = "reason_required"


@dataclass
class ScreeningOutcome:
    item_id: str
    external_id: str
    candidates: list[Candidate]
    no_match_message: str | None


def _facts(revision) -> InventoryFacts:
    return InventoryFacts(
        brand_raw=revision.brand_raw,
        brand_norm=revision.brand_norm,
        model_raw=revision.model_raw,
        model_norm=revision.model_norm,
        alternate_model_raw=revision.alternate_model_raw,
        alternate_model_norm=revision.alternate_model_norm,
        upc_raw=revision.upc_raw,
        upc_norm=revision.upc_norm,
        serial_raw=revision.serial_raw,
        date_code_raw=revision.date_code_raw,
        lot_code_raw=revision.lot_code_raw,
    )


def screen_inventory(ctx: TenantContext) -> list[ScreeningOutcome]:
    """Match current stock against current notices. Safe to repeat: results are keyed by revision and rule."""
    require_role(ctx, Role.OPERATOR)
    notices = [(revision, notice_facts(revision)) for revision in current_revisions()]
    screened_at = timezone.now().isoformat(timespec="seconds")
    outcomes = []
    for item in active_items(ctx):
        inventory_revision = item.current_revision
        found = []
        for recall_revision, facts in notices:
            result = evaluate(_facts(inventory_revision), facts)
            if not result.is_candidate:
                continue
            candidate, _ = Candidate.objects.get_or_create(
                tenant_id=ctx.tenant.id,
                inventory_revision=inventory_revision,
                recall_revision=recall_revision,
                rule_version=RULE_VERSION,
                defaults={"kind": result.kind, "reasons": result.reasons(), "created_by": ctx.user},
            )
            found.append(candidate)
        outcomes.append(
            ScreeningOutcome(
                item_id=str(item.id),
                external_id=item.external_id,
                candidates=found,
                no_match_message=None if found else NO_MATCH_WORDING.format(time=screened_at),
            )
        )
    return outcomes


def open_case(ctx: TenantContext, candidate_id, *, reason: str, request_id: str = "") -> tuple[Case, bool]:
    """Open, or return, the one durable case for this candidate's item and recall."""
    require_role(ctx, Role.OPERATOR)
    reason = (reason or "").strip()
    if not reason:
        raise ReasonRequired()

    with transaction.atomic():
        candidate = get_scoped_or_404(
            Candidate.objects.select_related("inventory_revision__item", "recall_revision__recall"),
            ctx,
            candidate_id,
        )
        item = InventoryItem.objects.select_for_update().get(pk=candidate.inventory_revision.item_id)
        recall = candidate.recall_revision.recall
        if item.current_revision_id != candidate.inventory_revision_id or (
            recall.current_revision_id != candidate.recall_revision_id
        ):
            raise CandidateOutdated()

        existing = Case.objects.filter(tenant_id=ctx.tenant.id, inventory_item=item, recall=recall).first()
        if existing:
            return existing, False
        try:
            with transaction.atomic():
                case = Case.objects.create(
                    tenant_id=ctx.tenant.id,
                    inventory_item=item,
                    recall=recall,
                    opened_by=ctx.user,
                    opened_reason=reason,
                    last_candidate=candidate,
                    last_screened_inventory_revision=candidate.inventory_revision,
                    last_screened_recall_revision=candidate.recall_revision,
                    # The candidate matches the current content, so it was screened against the
                    # current publication; that publication's fan-out need not repeat this case.
                    last_screened_publication_id=recall.current_publication_id,
                )
        except IntegrityError:
            return Case.objects.get(tenant_id=ctx.tenant.id, inventory_item=item, recall=recall), False
        record(
            ctx,
            "case.opened",
            case,
            case=case,
            metadata={"candidate_kind": candidate.kind},
            request_id=request_id,
        )
    return case, True
