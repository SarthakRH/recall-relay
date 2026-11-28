import pytest

from common.identifiers import normalize_identifier
from recalls.extraction import extract_identifiers
from recalls.matching import InventoryFacts, NoticeFacts, NoticeIdentifier, evaluate
from tests.t00 import notice_record


def t00_notice() -> NoticeFacts:
    record = notice_record()
    return NoticeFacts(
        title=record["Title"],
        description=record["Description"],
        product_names=tuple(p["Name"] for p in record["Products"]),
        identifiers=tuple(
            NoticeIdentifier(id=f"id-{n}", **vars(i)) for n, i in enumerate(extract_identifiers(record))
        ),
    )


def facts(brand=None, model=None, alternate=None, upc=None, date_code=None):
    return InventoryFacts(
        brand_raw=brand,
        brand_norm=normalize_identifier(brand),
        model_raw=model,
        model_norm=normalize_identifier(model),
        alternate_model_raw=alternate,
        alternate_model_norm=normalize_identifier(alternate),
        upc_raw=upc,
        upc_norm=normalize_identifier(upc),
        serial_raw=None,
        date_code_raw=date_code,
        lot_code_raw=None,
    )


def test_syn001_exact():
    result = evaluate(facts("Govee", "H7131", "H7131"), t00_notice())

    assert result.kind == "exact"
    matched_fields = [m["field"] for m in result.matched]
    assert matched_fields == ["model", "alternate_model", "brand"]
    assert result.matched[0]["quote"].startswith("This recall involves")
    assert {m["field"] for m in result.missing} == {"upc"}
    assert result.disagreeing == []


def test_syn002_truncated_model_is_ambiguous_and_lists_every_possible_model():
    result = evaluate(facts("Govee", "H713"), t00_notice())

    assert result.kind == "ambiguous"
    assert result.matched == [m for m in result.matched if m["field"] == "brand"]
    assert sorted(p["notice_value"] for p in result.partial) == [
        "H7130",
        "H7130101",
        "H7131",
        "H7132",
        "H7133",
        "H7134",
        "H7135",
    ]


def test_syn003_label_and_invoice_disagreement_is_conflicting():
    result = evaluate(facts("GoveeLife", "H7134", "H7143"), t00_notice())

    assert result.kind == "conflicting"
    assert [m["notice_value"] for m in result.matched if m["field"] == "model"] == ["H7134"]
    assert result.disagreeing == [
        {
            "field": "alternate_model",
            "inventory_value": "H7143",
            "explanation": "Not among the model identifiers extracted from this notice.",
        }
    ]


def test_syn004_missing_model_stays_unknown_candidate():
    result = evaluate(facts("GoveeLife"), t00_notice())

    assert result.kind == "missing_identifiers"
    assert {m["field"] for m in result.missing} == {"model", "upc"}
    assert "unknown" in result.summary.lower()


def test_exact_and_ambiguous_are_distinguishable():
    exact = evaluate(facts("Govee", "H7131"), t00_notice())
    ambiguous = evaluate(facts("Govee", "H713"), t00_notice())

    assert (exact.kind, ambiguous.kind) == ("exact", "ambiguous")
    assert exact.partial == [] and ambiguous.partial


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (facts(None, "H7131"), "ambiguous"),  # Exact model without brand evidence.
        (facts("Lasko", "H7131"), "conflicting"),  # Brand not named in the notice.
        (facts("Govee", "H7130-101"), "ambiguous"),  # Hyphen variant is not treated as exact.
        (facts("govee", " h7131 "), "exact"),  # Only case and whitespace are normalized.
        (facts("Govee", "H6001"), "unlisted_model"),  # Brand named; extraction could be incomplete.
        (facts("Lasko", "CD08500"), None),  # No identifier or brand overlap.
        (facts(None, None), None),
    ],
)
def test_classification_edges(item, expected):
    assert evaluate(item, t00_notice()).kind == expected


def test_brand_match_needs_whole_word():
    assert evaluate(facts("Gove", "H7131"), t00_notice()).kind == "conflicting"


def test_short_model_fragment_does_not_prefix_match():
    assert evaluate(facts("Govee", "H7"), t00_notice()).kind == "unlisted_model"


@pytest.mark.parametrize(
    ("date_code", "kind", "evidence_group"),
    [
        (" mar21 ", "exact", "matched"),
        ("JUN21", "conflicting", "disagreeing"),
        (None, "ambiguous", "missing"),
    ],
)
def test_date_scope_is_checked_before_giving_an_exact_match(date_code, kind, evidence_group):
    description = 'ExampleCo heater with TYPE QX7. Only units with "MAR21" or "APR21" date code are included.'
    notice = NoticeFacts(
        title="ExampleCo heater",
        description=description,
        product_names=(),
        identifiers=tuple(
            NoticeIdentifier(id=str(n), **vars(identifier))
            for n, identifier in enumerate(extract_identifiers({"Description": description}))
        ),
    )
    result = evaluate(facts("ExampleCo", "QX7", date_code=date_code), notice)
    assert result.kind == kind and result.is_candidate
    evidence = next(entry for entry in getattr(result, evidence_group) if entry["field"] == "date_code")
    start, end = evidence["span"]
    assert description[start:end] == evidence["quote"]
    assert evaluate(facts("ExampleCo", "QX7", "ZX900", date_code="MAR21"), notice).kind == "conflicting"


def test_uninterpreted_date_scope_remains_a_candidate_for_review():
    notice = NoticeFacts(
        "ExampleCo heater",
        "Only units manufactured from March 2021 through May 2021 are included.",
        (),
        (NoticeIdentifier("m1", "model", "QX7", "QX7", "Products[0].Model", 0, 3, "QX7"),),
    )
    result = evaluate(facts("ExampleCo", "QX7", date_code="MAR21"), notice)
    assert result.kind == "ambiguous"
    assert any(entry["field"] == "date_code" for entry in result.missing)


def test_notice_without_upcs_never_excludes_by_upc():
    result = evaluate(facts("Govee", "H7131", upc="0012345"), t00_notice())

    assert result.kind == "exact"
    assert any("lists no UPC" in m["explanation"] for m in result.missing)


def test_listed_upc_matches_only_exact_string():
    notice = NoticeFacts(
        title="Heater recall",
        description="",
        product_names=("Heater",),
        identifiers=(
            NoticeIdentifier("u1", "upc", "012345678905", "012345678905", "ProductUPCs[0]", 0, 12, "x"),
        ),
    )

    matched = evaluate(facts("Heater", upc="012345678905"), notice)
    dropped_zero = evaluate(facts("Heater", upc="12345678905"), notice)

    assert [m["field"] for m in matched.matched] == ["brand", "upc"]
    assert any(d["field"] == "upc" for d in dropped_zero.disagreeing)
