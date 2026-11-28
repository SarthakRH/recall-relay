"""Regression tests from the P1 checkpoint 4 live failures (no DB, no network).

Live call 1 repeated the rule summary "Obtain the full model number or brand" although the
brand was recorded and matched. Live call 2 cited a source that was never sent.
"""

import json

import pytest

from assistant.validation import ABSTAIN_SUMMARY, claimed_missing, validate_answer

CMP = "comparison:c1d46685-3930-451e-8459-66b547f39842:f5"
CMP_UPC = "comparison:c1d46685-3930-451e-8459-66b547f39842:f13"
STOCK = "stock:f5edd984-19bd-405f-b512-ba6632f02c07"
TITLE = "notice:ec1a6035-5593-4fa4-9238-6b895ebea30e:title"
EVIDENCE = "evidence:7650ba96-e43d-423c-8450-1c9dd66ed18a"
OMITTED = "evidence:9796bec3-7e91-43e9-82ea-da56e6483518"
SOURCES = {
    TITLE: "GoveeLife and Govee Smart Electric Space Heaters Recalled Due to Fire and Burn Hazards",
    STOCK: "product_name: Smart Space Heater\nbrand: Govee\nmodel: H713\nupc: (not recorded)",
    CMP: "Model partial: stock H713, notice H7130 (inventory value is a prefix of the listed model).",
    CMP_UPC: "UPC missing: The notice lists no UPC, so UPC cannot confirm or exclude this item.",
    EVIDENCE: "Both units: underside label reads GOVEE MODEL H7131, serials 22A-0101 and 22A-0102.",
}
PRESENT = {"brand"}  # Recorded on the stock and matched; model is partial, UPC missing.


def codes(result):
    return [e["code"] for e in result.errors]


def call_one(summary="Partial agreement only. Obtain the full model number or brand before deciding."):
    """The live call 1 answer shape, with the summary it actually returned by default."""
    return {
        "assessment": "possible_match",
        "summary": summary,
        "missing_fields": ["upc"],
        "citations": [
            {
                "source_id": TITLE,
                "quote": "GoveeLife and Govee Smart Electric Space Heaters",
                "claim": "Govee.",
            },
            {"source_id": STOCK, "quote": "brand: Govee\nmodel: H713", "claim": "Brand Govee, model H713."},
        ],
    }


def check(answer, **kwargs):
    kwargs.setdefault("present_fields", PRESENT)
    return validate_answer(json.dumps(answer), SOURCES, **kwargs)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Partial agreement only. Obtain the full model number or brand before deciding.",
            {"model", "brand"},
        ),
        ("The brand Govee matches, but the UPC is missing.", {"upc"}),
        ("The UPC is not recorded.", {"upc"}),
        ("We still need the date code and serial number.", {"date_code", "serial"}),
        ("The brand Govee matches the notice title.", set()),
    ],
)
def test_missing_claims_are_detected(text, expected):
    assert claimed_missing(text) == expected


def test_live_call_one_brand_already_present_is_rejected():
    result = check(call_one())
    assert codes(result) == ["missing_field_present"]
    assert result.errors[0]["field"] == "brand"
    assert result.answer["summary"] == ABSTAIN_SUMMARY


def test_asking_only_for_the_partial_model_is_allowed():
    result = check(call_one("Partial agreement only. Obtain the full model number before deciding."))
    assert result.ok, result.messages


def test_listing_a_present_field_as_missing_is_rejected_and_dropped():
    answer = call_one("The model is only a prefix of listed models.")
    answer["missing_fields"] = ["brand", "upc"]
    result = check(answer)
    assert codes(result) == ["missing_field_present"]
    assert result.answer["missing_fields"] == ["upc"]


def test_comparison_source_is_citable_and_checked():
    good = call_one("The stock model H713 is a prefix of listed models.")
    good["citations"].append(
        {"source_id": CMP, "quote": "Model partial: stock H713, notice H7130", "claim": "Prefix only."}
    )
    assert check(good).ok

    bad = call_one("The stock model H713 is a prefix of listed models.")
    bad["citations"].append({"source_id": CMP, "quote": "Model exact: stock H713", "claim": "Exact."})
    assert codes(check(bad)) == ["quote_not_in_source"]


def test_live_call_two_invalid_citation_is_rejected_and_reproducible_from_diagnostics():
    answer = {
        "assessment": "insufficient_evidence",
        "summary": "The UPC is not recorded.",
        "missing_fields": ["upc"],
        "citations": [
            {"source_id": STOCK, "quote": "upc: (not recorded)", "claim": "No UPC on the stock."},
            {"source_id": CMP_UPC, "quote": "UPC missing", "claim": "The notice lists no UPC."},
            {"source_id": "deterministic_comparison", "quote": "missing", "claim": "UPC missing."},
        ],
    }
    first = check(answer)
    assert codes(first) == ["source_not_provided"] and first.errors[0]["citation"] == 2
    diag = first.diagnostics
    assert diag["citations"][2] == {
        "source_id": "<nonconforming>",
        "known": False,
        "omitted": False,
        "quote_chars": 7,
        "quote_found": False,
    }

    # A fake-client answer rebuilt only from the diagnostics fails the same way.
    rebuilt = {
        "assessment": diag["assessment"],
        "summary": "x" * diag["summary_chars"],
        "missing_fields": diag["missing_fields"],
        "citations": [
            {
                "source_id": c["source_id"] if c["known"] else "unknown-source",
                "quote": SOURCES[c["source_id"]][: c["quote_chars"]]
                if c["quote_found"]
                else "?" * c["quote_chars"],
                "claim": "rebuilt",
            }
            for c in diag["citations"]
        ],
    }
    assert codes(check(rebuilt)) == codes(first)


def test_citing_omitted_evidence_is_rejected():
    answer = call_one("The label shows H7131.")
    answer["citations"].append({"source_id": OMITTED, "quote": "H7113", "claim": "Carton reads H7113."})
    result = check(answer, omitted_ids={OMITTED}, omitted_count=1)
    assert "source_omitted" in codes(result)


def test_conclusive_answer_with_omitted_evidence_abstains():
    result = check(call_one("The label shows H7131."), omitted_ids={OMITTED}, omitted_count=1)
    assert codes(result) == ["omitted_evidence"]


def test_abstaining_with_omitted_evidence_is_allowed():
    answer = {
        "assessment": "insufficient_evidence",
        "summary": "Some evidence was not shown, so no conclusion is given.",
        "missing_fields": [],
        "citations": [],
    }
    assert check(answer, omitted_ids={OMITTED}, omitted_count=1).ok


def test_diagnostics_hold_no_model_text():
    marker = "ZQX-MARKER-TEXT"
    answer = {
        "assessment": "possible_match",
        "summary": f"{marker} the brand is missing and the stock is safe to sell",
        "missing_fields": ["brand"],
        "citations": [
            {"source_id": f"{marker} source", "quote": f"{marker} quote", "claim": f"{marker} claim"}
        ],
    }
    result = check(answer)
    assert not result.ok
    stored = json.dumps(result.diagnostics) + json.dumps(result.messages) + json.dumps(result.answer)
    assert marker not in stored and "safe to sell" not in stored
    assert len(json.dumps(result.diagnostics)) < 2000
