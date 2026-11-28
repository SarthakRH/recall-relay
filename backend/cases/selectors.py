"""Tenant-scoped case and candidate reads."""

from django.db.models import QuerySet

from cases.models import Candidate, Case
from common.scoping import TenantContext, get_scoped_or_404, scope_to_tenant


def list_cases(ctx: TenantContext) -> QuerySet[Case]:
    return scope_to_tenant(Case.objects.select_related("inventory_item", "recall"), ctx).order_by(
        "-updated_at", "id"
    )


def get_case(ctx: TenantContext, case_id) -> Case:
    return get_scoped_or_404(
        Case.objects.select_related("inventory_item", "recall", "last_candidate"), ctx, case_id
    )


def list_candidates(ctx: TenantContext) -> QuerySet[Candidate]:
    return scope_to_tenant(Candidate.objects.all(), ctx).order_by("created_at", "id")


def get_candidate(ctx: TenantContext, candidate_id) -> Candidate:
    return get_scoped_or_404(Candidate.objects.all(), ctx, candidate_id)
