"""Final-only Case Assistant runs (no tool route approved): what the model sees and can cite.

Synthetic data, no database or model. The first live trial (2026-10-28, `uncited_conclusion`) had
only the case context, which lists evidence by id, so the final call had no citable span. A
final-only run now also has a server `read_evidence` system step; these tests cover both shapes and
keep the validator strict.
"""

import json
import uuid
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from assistant import agent
from assistant import agent_tools as tools
from assistant.client import build_payload

EVIDENCE_ID = str(uuid.uuid4())
LABEL_TEXT = "SYNTHETIC label text: Brand GoveeLife, Model H7131."
QUESTION = "Does the stored evidence show stock 0004170 matches recall 25036?"
MODEL = "openai/gpt-4.1-mini"


def _context_step():
    # Shape of get_case_context(): evidence appears as metadata only, never its text.
    context = {
        "case_id": str(uuid.uuid4()),
        "case_version": 2,
        "case_status": "open",
        "candidate_kind": "exact",
        "stock": {"external_id": "0004170", "brand": "GoveeLife", "model": "H7131"},
        "notice": {"recall_revision_id": str(uuid.uuid4()), "recall_number": "25036", "title": "Heaters"},
        "comparison_facts": [{"field": "model", "stock": "H7131", "notice": "H7131", "result": "matches"}],
        "evidence": [
            {"evidence_id": EVIDENCE_ID, "kind": "text", "origin": "other", "chars": len(LABEL_TEXT)}
        ],
        "stale": False,
    }
    return SimpleNamespace(kind="system", tool_name="get_case_context", status="ok", result=context)


def _server_read_step(items):
    # Shape of server_evidence_read(): the read_evidence result plus counts of what was not read.
    return SimpleNamespace(
        kind="system",
        tool_name="read_evidence",
        status="ok",
        result={"untrusted_evidence": items, "not_read": {"photo": 0, "empty": 0, "over_limit": 0}},
    )


def _label_item():
    return {
        "evidence_id": EVIDENCE_ID,
        "sha256": "0" * 64,
        "kind": "text",
        "origin": "other",
        "verification_status": "unverified",
        "spans": [{"span_id": "s1", "text": LABEL_TEXT}],
        "omitted_spans": 0,
    }


def _messages(*extra_steps, match_block=""):
    orchestrator = agent.Orchestrator.__new__(agent.Orchestrator)  # _final_messages uses no client or job.
    return orchestrator._final_messages(
        SimpleNamespace(question=QUESTION), [_context_step(), *extra_steps], match_block
    )


def _answer(assessment, evidence, next_step="human_review"):
    return json.dumps(
        {
            "assessment": assessment,
            "summary": "Synthetic summary of the stored case data.",
            "missing_fields": [],
            "evidence": evidence,
            "suggested_next_step": next_step,
        }
    )


def _validate(answer, messages, spans):
    return agent.validate_assessment(answer, spans, messages[1]["content"], set())


CITED = [{"evidence_id": EVIDENCE_ID, "span_id": "s1", "claim": "The label shows H7131."}]


# --- without any read (the shape of the first live trial) --------------------------------------


def test_without_a_read_there_is_no_citable_span_and_no_evidence_text():
    messages, spans = _messages()
    assert spans == {}
    assert EVIDENCE_ID in messages[1]["content"] and LABEL_TEXT not in messages[1]["content"]


def test_without_a_read_a_conclusion_cannot_validate_and_abstention_can():
    messages, spans = _messages()
    for evidence in ([], CITED):
        answer, errors = _validate(_answer("possible_match", evidence), messages, spans)
        assert answer is None and "uncited_conclusion" in errors
    answer, errors = _validate(_answer("insufficient_evidence", [], "request_evidence"), messages, spans)
    assert errors == [] and answer["evidence"] == []
    # The stored step keeps only errors[0]; "uncited_conclusion" sorts first and hides "unknown_span".
    assert sorted(["unknown_span", "uncited_conclusion"])[0] == "uncited_conclusion"


def test_final_instructions_say_what_to_do_without_read_evidence_spans():
    system = _messages()[0][0]["content"]
    assert "no read_evidence spans" in system and "insufficient_evidence" in system


def test_final_schema_limits_next_steps_without_a_completed_comparison():
    hold = json.loads(_answer("possible_match", CITED, "review_application_hold"))
    no_comparison = Draft202012Validator(agent._final_schema(set()))
    with_comparison = Draft202012Validator(agent._final_schema({"a-recall-revision"}))
    assert not no_comparison.is_valid(hold)
    assert with_comparison.is_valid(hold)
    for step in ("human_review", "request_evidence"):
        assert no_comparison.is_valid(json.loads(_answer("identifier_conflict", CITED, step)))


@pytest.mark.parametrize(
    ("kind", "description", "stock_date", "expected_limit", "safe_assessment"),
    [
        (
            "ambiguous",
            "Only units with date codes AA51 or AA52 are included in this recall.",
            "",
            "date_code_unrecorded",
            "insufficient_evidence",
        ),
        (
            "conflicting",
            "This recall covers heaters with model numbers LM27 and LM28.",
            "AA51",
            "identifier_conflict",
            "identifier_conflict",
        ),
    ],
)
def test_unresolved_screened_evidence_blocks_a_cited_match(
    monkeypatch, kind, description, stock_date, expected_limit, safe_assessment
):
    case = SimpleNamespace(
        last_candidate=SimpleNamespace(kind=kind),
        last_screened_inventory_revision=SimpleNamespace(date_code_raw=stock_date),
        last_screened_recall_revision=SimpleNamespace(description=description),
    )
    monkeypatch.setattr(tools, "_case", lambda tool: case)
    match_block = tools.assessment_match_block(SimpleNamespace())
    assert match_block == expected_limit
    messages, spans = _messages(_server_read_step([_label_item()]), match_block=match_block)
    data_text = messages[1]["content"]
    assert f'"match_block":"{expected_limit}"' in data_text

    compared = {"a-recall-revision"}
    schema = Draft202012Validator(agent._final_schema(compared, match_block))
    match = _answer("possible_match", CITED)
    assert not schema.is_valid(json.loads(match))
    assert agent.validate_assessment(match, spans, data_text, compared, match_block=match_block) == (
        None,
        ["unresolved_match_evidence"],
    )
    safe = _answer(safe_assessment, CITED, "request_evidence")
    assert schema.is_valid(json.loads(safe))
    answer, errors = agent.validate_assessment(safe, spans, data_text, compared, match_block=match_block)
    assert errors == [] and answer["assessment"] == safe_assessment


@pytest.mark.parametrize(
    ("description", "stock_date"),
    [
        ("This recall covers model LM27.", ""),
        ("Only units with date codes AA51 or AA52 are included in this recall.", "AA51"),
    ],
)
def test_date_guard_leaves_other_assessments_to_normal_validation(monkeypatch, description, stock_date):
    case = SimpleNamespace(
        last_candidate=SimpleNamespace(kind="exact"),
        last_screened_inventory_revision=SimpleNamespace(date_code_raw=stock_date),
        last_screened_recall_revision=SimpleNamespace(description=description),
    )
    monkeypatch.setattr(tools, "_case", lambda tool: case)
    assert tools.assessment_match_block(SimpleNamespace()) == ""


def test_final_citation_instructions_keep_evidence_and_span_ids_together():
    system = _messages()[0][0]["content"]
    assert "span_id from that same item's spans" in system
    assert "identifier conflict, suggest request_evidence or human_review" in system


# --- with the server read (final-only runs since t12-v3) ---------------------------------------


def test_server_read_puts_stored_text_and_citable_ids_in_the_final_payload():
    messages, spans = _messages(_server_read_step([_label_item()]))
    payload = build_payload(messages, agent.ASSESSMENT_SCHEMA, model=MODEL)
    sent = json.dumps(payload, ensure_ascii=False)
    assert "tools" not in payload and payload["response_format"]["type"] == "json_schema"
    assert LABEL_TEXT in sent and EVIDENCE_ID in sent
    data = payload["messages"][1]["content"]  # DATA is compact JSON inside the user message.
    assert f'"evidence_id":"{EVIDENCE_ID}"' in data and '"span_id":"s1"' in data and LABEL_TEXT in data
    assert list(spans) == [f"{EVIDENCE_ID}:s1"]


def test_a_conclusion_citing_the_server_read_span_validates_with_the_stored_quote():
    messages, spans = _messages(_server_read_step([_label_item()]))
    answer, errors = _validate(_answer("possible_match", CITED), messages, spans)
    assert errors == []
    assert answer["evidence"] == [{**CITED[0], "quote": LABEL_TEXT}]


def test_foreign_ids_and_invented_spans_are_rejected():
    messages, spans = _messages(_server_read_step([_label_item()]))
    for bad in (
        {"evidence_id": str(uuid.uuid4()), "span_id": "s1", "claim": "Another case's label."},
        {"evidence_id": EVIDENCE_ID, "span_id": "s9", "claim": "An invented span."},
    ):
        answer, errors = _validate(_answer("possible_match", [bad]), messages, spans)
        assert answer is None and "unknown_span" in errors and "uncited_conclusion" in errors
        # One bad citation beside a good one still fails the whole answer.
        answer, errors = _validate(_answer("possible_match", [CITED[0], bad]), messages, spans)
        assert answer is None and errors == ["unknown_span"]


def test_an_empty_server_read_permits_abstention_only():
    messages, spans = _messages(_server_read_step([]))
    assert spans == {}
    assert _validate(_answer("possible_match", CITED), messages, spans)[0] is None
    assert _validate(_answer("insufficient_evidence", [], "request_evidence"), messages, spans)[1] == []


def test_an_oversized_final_message_drops_the_read_and_falls_back_to_abstention():
    huge = {**_label_item(), "spans": [{"span_id": "s1", "text": "x" * agent.INPUT_BOUND}]}
    messages, spans = _messages(_server_read_step([huge]))
    assert spans == {} and '"omitted_results":1' in messages[1]["content"]


# --- server_evidence_read selection (database calls stubbed) --------------------------------------


def _evidence(kind="text", text=LABEL_TEXT):
    return SimpleNamespace(
        id=uuid.uuid4(), kind=kind, text=text, origin="other", content_sha256="0" * 64,
        verification_status="unverified",
    )  # fmt: skip


def _read_with(monkeypatch, rows):
    case = SimpleNamespace(evidence=SimpleNamespace(order_by=lambda *_: rows))
    monkeypatch.setattr(tools, "_case", lambda tool, **_: case)
    by_id = {str(e.id): e for e in rows}
    monkeypatch.setattr(tools, "_case_evidence", lambda case, ids: [by_id[i] for i in ids])
    tool = SimpleNamespace(read_spans={})
    return tools.server_evidence_read(tool), tool


def test_server_read_reads_text_only_and_counts_photos_and_empty_rows(monkeypatch):
    text, photo, empty = _evidence(), _evidence("photo", "Operator caption: label H7131"), _evidence(text=" ")
    result, tool = _read_with(monkeypatch, [text, photo, empty])
    assert [i["evidence_id"] for i in result["untrusted_evidence"]] == [str(text.id)]
    assert result["not_read"] == {"photo": 1, "empty": 1, "over_limit": 0}
    assert set(tool.read_spans) == {f"{text.id}:s1"}  # Never a photo's caption.


def test_server_read_drops_whole_items_over_the_byte_cap(monkeypatch):
    rows = [
        _evidence(text=f"SYNTHETIC label {n}: " + "y" * 590) for n in range(tools.MAX_SERVER_EVIDENCE + 2)
    ]
    result, tool = _read_with(monkeypatch, rows)
    items = result["untrusted_evidence"]
    size = len(json.dumps({"untrusted_evidence": items}, ensure_ascii=False).encode("utf-8"))
    assert 0 < len(items) < tools.MAX_SERVER_EVIDENCE and size <= tools.MAX_SERVER_EVIDENCE_BYTES
    assert result["not_read"]["over_limit"] == len(rows) - len(items)
    assert all(len(i["spans"]) == tools.MAX_SPANS_PER_EVIDENCE for i in items)  # Whole, never cut.
    assert {key.split(":")[0] for key in tool.read_spans} == {i["evidence_id"] for i in items}
