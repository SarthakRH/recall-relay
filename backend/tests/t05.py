"""Shared T05 setup: a real T00 case with an operator, a reviewer and one evidence item."""

from django.core.management import call_command

from cases.models import Case
from cases.services import open_case, screen_inventory
from cases.workflow import add_evidence, draft_hold_proposal
from common.scoping import TenantContext
from inventory.services import commit_import, create_import
from tests.conftest import make_member
from tests.t00 import T00_MAPPING, csv_bytes


def ctx_for(tenant, email, verified=False, **roles) -> TenantContext:
    user, membership = make_member(tenant, email, **roles)
    if verified:
        user.is_verified = lambda: True
    return TenantContext(user=user, tenant=tenant, membership=membership)


def exact_case(tenant, prefix="a", verified=False):
    """Import the T00 batch into `tenant`, screen it and open the SYN-001 (exact) case."""
    call_command("load_cpsc_fixture", verbosity=0)
    operator = ctx_for(tenant, f"operator@{prefix}.test", operator=True)
    reviewer = ctx_for(tenant, f"reviewer@{prefix}.test", verified=verified, reviewer=True)
    staged = create_import(operator, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
    commit_import(
        operator,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        exclude_invalid_rows=True,
    )
    outcome = next(o for o in screen_inventory(operator) if o.external_id == "0004170")
    case, _ = open_case(operator, outcome.candidates[0].id, reason="Exact listed model")
    return {"operator": operator, "reviewer": reviewer, "case": case}


def refreshed(case) -> Case:
    return Case.objects.get(pk=case.pk)


def with_evidence(world, text="Label photo transcribed: GOVEE H7131, SN 22A-0098."):
    case = refreshed(world["case"])
    evidence = add_evidence(
        world["operator"], case.id, text=text, origin="stock_check", expected_version=case.version
    )
    return evidence


def pending_proposal(world, quantity=4):
    evidence = with_evidence(world)
    case = refreshed(world["case"])
    proposal = draft_hold_proposal(
        world["reviewer"],
        case.id,
        reason="Exact listed model and label confirmed; record an internal hold.",
        quantity=quantity,
        assignee_id=world["operator"].user.pk,
        evidence_ids=[str(evidence.id)],
        expected_version=case.version,
    )
    return proposal, evidence
