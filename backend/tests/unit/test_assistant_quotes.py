"""Citation exact matching around quotes, escapes and alterations (post-repair live check follow-up).

The live check failed exact matching on a quote of the old multi-line comparison source.
Its text was not stored, so the cause is unconfirmed. These tests pin the behavior: facts
are plain single lines, and validation stays exact (no fuzzy matching, no unescaping).
"""

import json
from types import SimpleNamespace

import pytest

from assistant.context import comparison_facts
from assistant.validation import validate_answer

STOCK = "stock:f5edd984-19bd-405f-b512-ba6632f02c07"
F5 = "comparison:c1d46685-3930-451e-8459-66b547f39842:f5"
F6 = "comparison:c1d46685-3930-451e-8459-66b547f39842:f6"
SOURCES = {
    STOCK: 'brand: Govee\nmodel: H7"131\nupc: (not recorded)',
    F5: "Model partial: stock H713, notice H7130 (inventory value is a prefix of the listed model).",
    F6: "Model partial: stock H713, notice H7130101 (inventory value is a prefix of the listed model).",
}


def answer_citing(source_id, quote):
    return {
        "assessment": "insufficient_evidence",
        "summary": "The model is only partially recorded.",
        "missing_fields": ["model"],
        "citations": [{"source_id": source_id, "quote": quote, "claim": "Partial model."}],
    }


def codes(raw):
    return [e["code"] for e in validate_answer(raw, SOURCES).errors]


def fake_case(reasons):
    candidate = SimpleNamespace(reasons=reasons, rule_version="match-v1", kind="ambiguous")
    return SimpleNamespace(last_candidate=candidate, status="open")


def test_facts_are_plain_single_lines_even_when_stored_values_hold_quotes():
    reasons = {
        "matched": [
            {"field": "brand", "inventory_value": 'Go"vee', "quote": "Govee", "source_field": "Title"}
        ],
        "partial": [
            {
                "field": "model",
                "inventory_value": 'H7"1\\3\nX',
                "notice_value": "H7130",
                "relation": "inventory value is a prefix of the listed model",
                "qualifier": '(including the "H7130101" variation)',
            }
        ],
        "missing": [{"field": "upc", "explanation": "The notice lists no UPC."}],
        "notes": ["A note\nover two lines."],
        "summary": "Obtain the full model number or brand before deciding.",
    }
    facts = comparison_facts(fake_case(reasons))
    for fact in facts:
        assert '"' not in fact and "\\" not in fact and "\n" not in fact
        assert len(fact) <= 200
        assert json.dumps(fact) == f'"{fact}"'  # Nothing in a fact is escaped in the JSON prompt.
    assert (
        "Model partial: stock H7'1/3 X, notice H7130 (inventory value is a prefix of the listed model)."
        in facts
    )
    assert "Notice qualifier for H7130: (including the 'H7130101' variation)." in facts
    assert not any("Obtain the full model number" in f for f in facts)


def test_quoted_model_identifier_in_stored_text_matches_when_copied_exactly():
    # json.dumps writes the double quote as \" and json.loads restores it: the decoded quote is exact.
    raw = json.dumps(answer_citing(STOCK, 'model: H7"131'))
    assert '\\"' in raw
    assert codes(raw) == []


def test_literal_json_escapes_in_a_quote_are_not_unescaped():
    # The model copied the escaped form: the decoded quote keeps a backslash and must fail.
    assert codes(json.dumps(answer_citing(STOCK, 'model: H7\\"131'))) == ["quote_not_in_source"]
    # A literal backslash-n instead of a real line break must fail too.
    assert codes(json.dumps(answer_citing(STOCK, "brand: Govee\\nmodel"))) == ["quote_not_in_source"]
    # The real line break, copied exactly, passes.
    assert codes(json.dumps(answer_citing(STOCK, "brand: Govee\nmodel"))) == []


@pytest.mark.parametrize(
    "quote",
    [
        "Model partial: stock H713, notice H7131",  # Wrong identifier.
        "model partial: stock H713, notice H7130",  # Case changed.
        "Model partial:  stock H713, notice H7130",  # Extra space.
        "Model partial: stock H713, notice H7130 (inventory value is a prefix of a listed model).",
        "Model partial: stock 'H713', notice H7130",  # Quote marks added.
    ],
)
def test_altered_citation_is_rejected(quote):
    assert codes(json.dumps(answer_citing(F5, quote))) == ["quote_not_in_source"]


def test_exact_fact_quote_passes():
    assert codes(json.dumps(answer_citing(F5, SOURCES[F5]))) == []


def test_a_quote_spanning_two_facts_is_rejected():
    assert codes(json.dumps(answer_citing(F5, SOURCES[F5] + " " + SOURCES[F6]))) == ["quote_not_in_source"]
