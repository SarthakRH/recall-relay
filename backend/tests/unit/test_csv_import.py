import pytest

from inventory.csv_import import MAX_DATA_ROWS, mapping_errors, parse_inventory_csv
from tests.t00 import T00_MAPPING, csv_bytes

BASIC = {"external_id": "id", "product_name": "name", "quantity": "qty", "location": "loc"}


def parse(text: str, mapping=BASIC):
    return parse_inventory_csv(text.encode("utf-8"), mapping)


def test_t00_batch_parses_five_rows_and_flags_the_duplicate():
    parsed = parse_inventory_csv(csv_bytes(), T00_MAPPING)

    assert parsed.file_errors == []
    assert len(parsed.rows) == 5
    by_ref = {row["raw"]["row_ref"]: row for row in parsed.rows}
    assert [r["raw"]["row_ref"] for r in parsed.valid_rows] == ["SYN-001", "SYN-002", "SYN-003", "SYN-004"]
    duplicate = by_ref["SYN-005"]
    assert duplicate["row_number"] == 6
    assert "Duplicate external_id '0004170': also on row 2" in duplicate["errors"][0]
    assert by_ref["SYN-001"]["warnings"] == ["external_id is repeated on row 6."]


def test_t00_identifiers_stay_strings_with_leading_zeros():
    parsed = parse_inventory_csv(csv_bytes(), T00_MAPPING)
    values = {row["raw"]["row_ref"]: row["values"] for row in parsed.rows}

    assert values["SYN-001"]["external_id"] == "0004170"
    assert values["SYN-001"]["lot_code"] == "007-A"
    assert values["SYN-003"]["alternate_model"] == "H7143"
    assert values["SYN-004"]["model"] is None  # Blank is missing, not an empty string.
    assert values["SYN-004"]["lot_code"] is None
    assert all(isinstance(v, str) for row in values.values() for v in row.values() if v is not None)


def test_raw_row_keeps_unmapped_columns_including_synthetic_label():
    row = parse_inventory_csv(csv_bytes(), T00_MAPPING).rows[0]

    assert row["raw"]["data_origin"] == "SYNTHETIC DEMO DATA - NOT REAL STOCK"
    assert row["raw"]["notes"] == "Invented exact-model row"


@pytest.mark.parametrize(
    ("qty", "message"),
    [
        ("-1", "whole number"),
        ("2.5", "whole number"),
        ("1e3", "whole number"),
        ("", "quantity (qty) is required"),
    ],
)
def test_invalid_quantities_are_row_errors(qty, message):
    parsed = parse(f"id,name,qty,loc\nA1,Heater,{qty},Bin 1\n")

    assert len(parsed.rows) == 1
    assert any(message in error for error in parsed.rows[0]["errors"])


def test_zero_quantity_and_leading_zero_quantity_are_accepted():
    parsed = parse("id,name,qty,loc\nA1,Heater,0,Bin\nA2,Heater,007,Bin\n")

    assert parsed.error_rows == []


def test_missing_required_value_and_wrong_column_count_are_reported_not_dropped():
    parsed = parse("id,name,qty,loc\n,Heater,1,Bin\nA2,Heater,1\nA3,Heater,1,Bin,extra\n")

    assert len(parsed.rows) == 3
    assert "external_id (id) is required." in parsed.rows[0]["errors"]
    assert "Expected 4 columns, found 3." in parsed.rows[1]["errors"]
    assert "Expected 4 columns, found 5." in parsed.rows[2]["errors"]
    assert parsed.rows[2]["raw"]["__extra_values__"] == ["extra"]


def test_overlong_field_is_a_row_error():
    parsed = parse(f"id,name,qty,loc\n{'X' * 129},Heater,1,Bin\n")

    assert "longer than 128" in parsed.rows[0]["errors"][0]


def test_formula_like_text_is_kept_as_text():
    parsed = parse('id,name,qty,loc\nA1,"=HYPERLINK(""x"")",1,Bin\n')

    assert parsed.rows[0]["values"]["product_name"] == '=HYPERLINK("x")'


def test_non_utf8_file_is_rejected_at_file_level():
    parsed = parse_inventory_csv("id,name,qty,loc\nA1,Caf\xe9,1,Bin\n".encode("latin-1"), BASIC)

    assert parsed.rows == []
    assert "not valid UTF-8" in parsed.file_errors[0]


def test_utf8_bom_is_accepted():
    parsed = parse_inventory_csv("﻿id,name,qty,loc\nA1,Heater,1,Bin\n".encode(), BASIC)

    assert parsed.file_errors == []
    assert parsed.rows[0]["values"]["external_id"] == "A1"


def test_header_problems_are_file_errors():
    assert "repeats column names" in parse("id,id,name,qty,loc\n").file_errors[0]
    assert "no header" in parse("").file_errors[0]


def test_unterminated_quote_is_a_file_error():
    parsed = parse('id,name,qty,loc\nA1,"Heater,1,Bin\n')

    assert parsed.file_errors and "CSV syntax error" in parsed.file_errors[0]


def test_row_limit_is_enforced():
    body = "".join(f"A{i},Heater,1,Bin\n" for i in range(MAX_DATA_ROWS + 1))
    parsed = parse("id,name,qty,loc\n" + body)

    assert any("more than" in error for error in parsed.file_errors)


def test_mapping_is_validated():
    assert "Unknown target fields" in mapping_errors({**BASIC, "colour": "c"})[0]
    assert (
        "missing required fields: location"
        in mapping_errors({k: v for k, v in BASIC.items() if k != "location"})[0]
    )
    assert "not found in the header" in parse("id,name,qty\nA1,H,1\n").file_errors[0]


def test_hashes_are_stable():
    first = parse_inventory_csv(csv_bytes(), T00_MAPPING)
    second = parse_inventory_csv(csv_bytes(), dict(reversed(list(T00_MAPPING.items()))))

    assert first.file_sha256 == second.file_sha256
    assert first.mapping_sha256 == second.mapping_sha256
