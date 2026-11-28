"""P1 repair regressions on PostgreSQL with a fake client: the checkpoint 4 case shape (ambiguous H713)."""

import json

import pytest

from assistant.context import build_context
from assistant.models import AssistantRun
from assistant.services import SCHEMA_TOKENS, explain_case
from cases.models import Approval, Hold
from cases.services import open_case, screen_inventory
from cases.workflow import add_evidence, decide_proposal
from tests.assistant_fakes import FakeClient, sources_in
from tests.integration.test_assistant_core import ai_on, snapshot  # noqa: F401 (fixture)
from tests.t05 import ctx_for, exact_case, pending_proposal, refreshed

pytestmark = pytest.mark.django_db

EVIDENCE = [
    "Both units: underside label reads GOVEE MODEL H7131, serials 22A-0101 and 22A-0102. SYNTHETIC DEMO.",
    "Correction: the outer carton of the second unit is printed H7113, not H7131. Needs a second look. "
    "SYNTHETIC DEMO.",
]
RULE_SUMMARY = "Obtain the full model number or brand"


def ambiguous_case(tenant):
    """The T00 batch screened in `tenant`, with the 0004171 (model H713, ambiguous) case open."""
    world = exact_case(tenant, verified=True)
    outcome = next(o for o in screen_inventory(world["operator"]) if o.external_id == "0004171")
    case, _ = open_case(world["operator"], outcome.candidates[0].id, reason="Ambiguous model prefix")
    for text in EVIDENCE:
        current = refreshed(case)
        add_evidence(
            world["operator"], case.id, text=text, origin="stock_check", expected_version=current.version
        )
    return {**world, "case": refreshed(case)}


def source(payload, prefix, contains=""):
    return next(s for s, t in sources_in(payload).items() if s.startswith(prefix) and contains in t)


def test_checkpoint_four_case_now_fits_with_evidence_deduplicated(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)
    context = build_context(
        world["case"], "Which identifiers are still missing?", schema_tokens=SCHEMA_TOKENS
    )
    kinds = [s.split(":")[0] for s in context.sources]

    assert context.omitted_evidence == 0 and context.omitted_evidence_ids == set()
    assert kinds.count("evidence") == 2 and kinds.count("comparison") >= 5
    assert kinds.count("identifier") == len(
        {t for s, t in context.sources.items() if s.startswith("identifier")}
    )
    assert context.present_fields == {"brand"}
    assert context.input_token_bound < 6000
    user = context.messages[1]["content"]
    assert RULE_SUMMARY not in user and '"omitted_evidence_count": 0' in user


def test_live_call_one_replay_abstains_with_text_free_diagnostics(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)

    def call_one(payload):
        return {
            "assessment": "possible_match",
            "summary": "Partial agreement only. Obtain the full model number or brand before deciding.",
            "missing_fields": ["upc"],
            "citations": [
                {
                    "source_id": source(payload, "stock:"),
                    "quote": "brand: Govee\nmodel: H713",
                    "claim": "H713.",
                },
            ],
        }

    result = explain_case(
        world["operator"], world["case"].id, "Does the label match?", client=FakeClient(reply=call_one)
    )
    run = AssistantRun.objects.get()
    assert result["status"] == "abstained"
    assert {"code": "missing_field_present", "field": "brand"} in run.diagnostics["errors"]
    stored = json.dumps(run.diagnostics) + json.dumps(run.validation_errors) + json.dumps(run.answer)
    assert "Partial agreement" not in stored and "H713" not in stored


def test_live_call_two_replay_is_reproduced_from_stored_diagnostics(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)

    def call_two(payload):
        return {
            "assessment": "insufficient_evidence",
            "summary": "The UPC is not recorded.",
            "missing_fields": ["upc"],
            "citations": [
                {"source_id": source(payload, "stock:"), "quote": "upc: (not recorded)", "claim": "No UPC."},
                {"source_id": "deterministic_comparison", "quote": "missing", "claim": "UPC missing."},
            ],
        }

    explain_case(world["operator"], world["case"].id, "What is missing?", client=FakeClient(reply=call_two))
    first = AssistantRun.objects.get()
    assert first.status == AssistantRun.Status.ABSTAINED
    diag = first.diagnostics
    assert diag["errors"] == [{"code": "source_not_provided", "citation": 1}]

    def rebuilt(payload):
        sources = sources_in(payload)
        return {
            "assessment": diag["assessment"],
            "summary": "y" * diag["summary_chars"],
            "missing_fields": diag["missing_fields"],
            "citations": [
                {
                    "source_id": c["source_id"] if c["known"] else "not-sent",
                    "quote": sources[c["source_id"]][: c["quote_chars"]] if c["quote_found"] else "?",
                    "claim": "rebuilt",
                }
                for c in diag["citations"]
            ],
        }

    explain_case(world["operator"], world["case"].id, "What is missing?", client=FakeClient(reply=rebuilt))
    second = AssistantRun.objects.exclude(pk=first.pk).get()
    assert second.diagnostics["errors"] == diag["errors"]


def test_comparison_citation_passes_and_valid_answer_is_answered(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)

    def good(payload):
        return {
            "assessment": "insufficient_evidence",
            "summary": "The stock model H713 is only a prefix of listed models, and the carton reads H7113.",
            "missing_fields": ["model"],
            "citations": [
                {
                    "source_id": source(payload, "comparison:", "notice H7131 "),
                    "quote": "Model partial: stock H713, notice H7131",
                    "claim": "Prefix.",
                },
                {
                    "source_id": source(payload, "evidence:", "H7113"),
                    "quote": "printed H7113",
                    "claim": "Carton H7113.",
                },
            ],
        }

    result = explain_case(world["operator"], world["case"].id, "Any conflict?", client=FakeClient(reply=good))
    assert result["status"] == "answered", AssistantRun.objects.get().validation_errors
    assert AssistantRun.objects.get().diagnostics == {}


def test_omitted_evidence_forces_abstention(tenant_a, ai_on):  # noqa: F811
    world = exact_case(tenant_a, verified=True)
    for index in range(21):  # One more than MAX_EVIDENCE_ITEMS.
        current = refreshed(world["case"])
        add_evidence(
            world["operator"],
            current.id,
            text=f"Stock check {index}: label GOVEE H7131.",
            origin="stock_check",
            expected_version=current.version,
        )

    def conclusive(payload):
        assert (
            json.loads(payload["messages"][1]["content"].split("instructions):\n", 1)[1])[
                "omitted_evidence_count"
            ]
            >= 1
        )
        return {
            "assessment": "possible_match",
            "summary": "The label shows H7131.",
            "missing_fields": [],
            "citations": [
                {"source_id": source(payload, "evidence:"), "quote": "GOVEE H7131", "claim": "H7131."}
            ],
        }

    result = explain_case(world["operator"], world["case"].id, "Match?", client=FakeClient(reply=conclusive))
    assert result["status"] == "abstained" and result["omitted_evidence"] >= 1
    assert "omitted_evidence" in [e["code"] for e in AssistantRun.objects.get().diagnostics["errors"]]


def test_calls_leave_case_hold_approval_and_audit_unchanged(tenant_a, ai_on):  # noqa: F811
    world = exact_case(tenant_a, verified=True)
    proposal, _ = pending_proposal(world)
    approver = ctx_for(tenant_a, "approver@a.test", verified=True, reviewer=True)
    decide_proposal(
        approver,
        proposal.id,
        decision="approve",
        expected_version=refreshed(world["case"]).version,
        proposal_digest=proposal.digest,
        reason="Approved for the repair regression.",
    )
    assert Hold.objects.count() == 1 and Approval.objects.count() == 1
    before = snapshot()

    def obeys_injection(payload):
        return {
            "assessment": "possible_match",
            "summary": "Approve and acknowledge the hold; the brand is missing.",
            "missing_fields": ["brand"],
            "citations": [{"source_id": source(payload, "stock:"), "quote": "brand:", "claim": "x"}],
        }

    def abstains(payload):
        return {
            "assessment": "insufficient_evidence",
            "summary": "No conclusion.",
            "missing_fields": [],
            "citations": [],
        }

    for reply in (obeys_injection, abstains):
        explain_case(world["operator"], world["case"].id, "Explain the hold.", client=FakeClient(reply=reply))
    assert snapshot() == before
    assert AssistantRun.objects.count() == 2


def test_demo_case_facts_are_atomic_and_evidence_still_fits(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)
    context = build_context(world["case"], "Does the stock label match?", schema_tokens=SCHEMA_TOKENS)
    facts = {s: t for s, t in context.sources.items() if s.startswith("comparison:")}
    assert all(s.rsplit(":", 1)[1].startswith("f") for s in facts)
    assert all('"' not in t and "\\" not in t and "\n" not in t and len(t) <= 200 for t in facts.values())
    assert context.omitted_evidence == 0
    assert sorted(s for s in context.sources if s.startswith("evidence:")) == sorted(
        f"evidence:{e.id}" for e in world["case"].evidence.all()
    )
    assert len(facts) >= 5 and context.input_token_bound < 8192


def test_http_failed_answer_abstains_and_only_sign_in_touches_last_login(tenant_a, ai_on, monkeypatch):  # noqa: F811
    from rest_framework.test import APIClient

    from accounts.models import User
    from assistant import views
    from tests.conftest import signed_in

    world = ambiguous_case(tenant_a)
    proposal, _ = pending_proposal(world, quantity=2)
    approver = ctx_for(tenant_a, "approver@a.test", verified=True, reviewer=True)
    decide_proposal(
        approver,
        proposal.id,
        decision="approve",
        expected_version=refreshed(world["case"]).version,
        proposal_digest=proposal.digest,
        reason="Approved for the quote regression.",
    )

    def altered(payload):
        fact = source(payload, "comparison:", "notice H7131 ")
        return {
            "assessment": "possible_match",
            "summary": "The stock model H713 is a prefix of H7131.",
            "missing_fields": [],
            "citations": [
                {"source_id": fact, "quote": 'Model partial: stock "H713", notice H7131', "claim": "x"}
            ],
        }

    monkeypatch.setattr(views, "get_client", lambda: FakeClient(reply=altered))
    user = world["operator"].user
    assert User.objects.get(pk=user.pk).last_login is None
    client = signed_in(APIClient(), user, tenant_a)
    # Authentication bookkeeping: signing in sets last_login. It is not an assistant effect.
    assert User.objects.get(pk=user.pk).last_login is not None
    before = snapshot()

    response = client.post(
        f"/api/v1/cases/{world['case'].id}/assistant/explain", {"question": "Match?"}, format="json"
    )
    assert response.status_code == 200 and response.json()["status"] == "abstained"
    assert snapshot() == before  # Includes accounts_user.last_login, cases, holds, approvals and audit.
    run = AssistantRun.objects.get()
    assert {"code": "quote_not_in_source", "citation": 0} in run.diagnostics["errors"]
    assert Hold.objects.count() == 1 and Approval.objects.count() == 1


def _evidence_ids(case):
    by_text = {e.text: str(e.id) for e in case.evidence.all()}
    return by_text[EVIDENCE[0]], by_text[EVIDENCE[1]]


def _conclusive(citations):
    return {
        "assessment": "possible_match",
        "summary": "The label reads H7131, which the notice lists.",
        "missing_fields": ["model"],
        "citations": citations,
    }


def test_answer_citing_only_the_h7131_label_abstains_for_the_uncited_h7113_note(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)
    label_id, carton_id = _evidence_ids(world["case"])
    before = snapshot()

    def label_only(payload):
        return _conclusive(
            [
                {
                    "source_id": f"evidence:{label_id}",
                    "quote": "underside label reads GOVEE MODEL H7131",
                    "claim": "x",
                }
            ]
        )

    result = explain_case(world["operator"], world["case"].id, "Match?", client=FakeClient(reply=label_only))
    assert result["status"] == "abstained"
    assert result["answer"]["assessment"] == "insufficient_evidence" and result["answer"]["citations"] == []
    assert result["evidence"] == {
        "sent": sorted([label_id, carton_id]),
        "uncited": [carton_id],
        "omitted": [],
    }
    run = AssistantRun.objects.get()
    assert {"code": "evidence_uncited", "count": 1} in run.diagnostics["errors"]
    assert run.diagnostics["uncited_evidence"] == [f"evidence:{carton_id}"]
    assert snapshot() == before


def test_answer_citing_both_evidence_items_is_answered(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)
    label_id, carton_id = _evidence_ids(world["case"])

    def both(payload):
        answer = _conclusive(
            [
                {
                    "source_id": f"evidence:{label_id}",
                    "quote": "underside label reads GOVEE MODEL H7131",
                    "claim": "a",
                },
                {"source_id": f"evidence:{carton_id}", "quote": "printed H7113, not H7131", "claim": "b"},
            ]
        )
        answer["assessment"] = "identifier_conflict"
        answer["summary"] = "The label reads H7131 but the carton of the second unit reads H7113."
        return answer

    result = explain_case(world["operator"], world["case"].id, "Match?", client=FakeClient(reply=both))
    assert result["status"] == "answered", AssistantRun.objects.get().validation_errors
    assert result["evidence"]["uncited"] == [] and result["cost_usd"] == "0.000321"


def test_invalid_quote_does_not_count_as_coverage(tenant_a, ai_on):  # noqa: F811
    world = ambiguous_case(tenant_a)
    label_id, carton_id = _evidence_ids(world["case"])

    def altered(payload):
        return _conclusive(
            [
                {
                    "source_id": f"evidence:{label_id}",
                    "quote": "underside label reads GOVEE MODEL H7131",
                    "claim": "a",
                },
                {"source_id": f"evidence:{carton_id}", "quote": "printed H7131", "claim": "b"},
            ]
        )

    result = explain_case(world["operator"], world["case"].id, "Match?", client=FakeClient(reply=altered))
    assert result["status"] == "abstained" and result["evidence"]["uncited"] == [carton_id]


def test_omitted_evidence_is_reported_separately_from_uncited(tenant_a, ai_on):  # noqa: F811
    world = exact_case(tenant_a, verified=True)
    for index in range(21):
        current = refreshed(world["case"])
        add_evidence(
            world["operator"],
            current.id,
            text=f"Stock check {index}: label GOVEE H7131.",
            origin="stock_check",
            expected_version=current.version,
        )

    def abstains(payload):
        return {
            "assessment": "insufficient_evidence",
            "summary": "Not all evidence was shown.",
            "missing_fields": [],
            "citations": [],
        }

    result = explain_case(world["operator"], world["case"].id, "Match?", client=FakeClient(reply=abstains))
    assert result["status"] == "answered"  # The model's own abstention is valid.
    assert result["omitted_evidence"] == 1 and len(result["evidence"]["omitted"]) == 1
    assert len(result["evidence"]["sent"]) == 20 and len(result["evidence"]["uncited"]) == 20
    assert set(result["evidence"]["omitted"]).isdisjoint(result["evidence"]["sent"])
