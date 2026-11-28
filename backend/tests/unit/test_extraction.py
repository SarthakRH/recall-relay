from recalls.extraction import extract_date_code_scope, extract_identifiers, extract_models_from_text
from tests.t00 import manifest, notice_record


def test_t00_notice_yields_exactly_the_stated_models_with_provenance():
    record = notice_record()
    found = extract_identifiers(record)

    assert [i.value_raw for i in found] == ["H7130", "H7130101", "H7131", "H7132", "H7133", "H7134", "H7135"]
    for identifier in found:
        assert identifier.source_field == "Description"
        # Offsets point at the literal text in the preserved original description.
        assert record["Description"][identifier.span_start : identifier.span_end] == identifier.value_raw
        assert identifier.value_raw in identifier.quote
        assert identifier.range_wording is False


def test_t00_extraction_agrees_with_the_manifest():
    stated = manifest()["public_fixtures"][0]["affected_identifiers_as_stated_in_notice"]["model_numbers"]

    assert sorted(i.value_raw for i in extract_identifiers(notice_record())) == sorted(
        s.split()[0] for s in stated
    )


def test_variation_qualifier_is_preserved():
    by_value = {i.value_raw: i for i in extract_identifiers(notice_record())}

    assert by_value["H7130101"].qualifier == "(including the H7130101 variation)"
    assert by_value["H7130"].qualifier == ""


def test_empty_structured_fields_produce_no_identifiers_not_a_negative_claim():
    record = notice_record()
    assert record["ProductUPCs"] == []
    assert record["Products"][0]["Model"] == ""

    assert [i for i in extract_identifiers(record) if i.kind == "upc"] == []


def test_sentences_without_model_wording_are_ignored():
    text = "Units measure 9 inches to 26 inches. They fail UL1278 tests. The model number is on the label."

    assert extract_models_from_text(text, "Description") == []


def test_range_wording_is_flagged_and_never_expanded():
    found = extract_models_from_text("Affected models are AB100 through AB199.", "Description")

    assert [i.value_raw for i in found] == ["AB100", "AB199"]
    assert all(i.range_wording for i in found)


def test_model_no_abbreviation_does_not_split_the_sentence():
    found = extract_models_from_text("It has Model No. XY-2040 printed on it.", "Description")

    assert [i.value_raw for i in found] == ["XY-2040"]


def test_tokens_need_letters_and_digits():
    found = extract_models_from_text("Model numbers 1500, WATT, B074MWKSLX and 12A.", "Description")

    assert [i.value_raw for i in found] == ["B074MWKSLX"]


def test_short_models_require_an_explicit_label_or_structured_field():
    description = "Pack code AX1 is printed nearby. The rating label shows “TYPE QX7” and model ZX3."
    found = extract_identifiers({"Description": description, "Products": [{"Model": "RX8"}]})
    assert [i.value_raw for i in found] == ["RX8", "QX7", "ZX3"]
    assert all(description[i.span_start : i.span_end] == i.value_raw for i in found[1:])
    assert not extract_models_from_text("The model plate also shows voltage code AX1.", "Description")
    mixed = extract_models_from_text('Model QX7 and date codes "MAR21" or "APR21".', "Description")
    assert [item.value_raw for item in mixed] == ["QX7"]


def test_date_scope_uses_only_the_literal_exclusive_list():
    text = 'Synthetic example. Only units with date codes "MAR21", "APR21", or "MAY21" are included.'
    scope = extract_date_code_scope(text)
    assert scope.allowed == ("APR21", "MAR21", "MAY21")
    assert text[scope.span_start : scope.span_end] == scope.quote
    assert extract_date_code_scope("No manufacturing information here.") is None
    assert not extract_date_code_scope("Only units with date codes MAR21 through MAY21 are included.").allowed
    assert not extract_date_code_scope(
        "Only units with MAR21 date code are included, except blue units."
    ).allowed


def test_structured_model_and_upc_fields_are_used_when_present():
    record = {
        "Description": "No identifiers here.",
        "Products": [{"Name": "Heater", "Model": "QX-01, QX-02"}],
        "ProductUPCs": [{"UPC": "012345678905"}],
    }
    found = extract_identifiers(record)

    assert [(i.kind, i.value_raw, i.source_field) for i in found] == [
        ("model", "QX-01", "Products[0].Model"),
        ("model", "QX-02", "Products[0].Model"),
        ("upc", "012345678905", "ProductUPCs[0]"),
    ]
