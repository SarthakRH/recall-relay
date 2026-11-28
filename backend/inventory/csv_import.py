"""Pure CSV parsing and row validation for inventory imports (master guide §7.6).

Every value is kept as a string. Nothing is coerced to a number except `quantity`,
which must be a non-negative integer. Invalid rows are reported, never dropped.
"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field

from common.identifiers import canonical_sha256

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_DATA_ROWS = 5000

# Target field -> maximum length. `alternate_model` and `lot_code` extend the guide's recommended
# columns so that supplier-invoice models and lot codes keep their own provenance.
TARGET_FIELDS: dict[str, int] = {
    "external_id": 128,
    "product_name": 500,
    "quantity": 12,
    "location": 255,
    "brand": 128,
    "model": 128,
    "alternate_model": 128,
    "serial": 128,
    "date_code": 64,
    "lot_code": 64,
    "upc": 32,
    "sku": 128,
    "observed_at": 64,
}
REQUIRED_FIELDS = ("external_id", "product_name", "quantity", "location")
QUANTITY_PATTERN = re.compile(r"^[0-9]+$")


@dataclass
class ParsedImport:
    file_sha256: str
    mapping_sha256: str
    header: list[str] = field(default_factory=list)
    file_errors: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)

    @property
    def valid_rows(self) -> list[dict]:
        return [row for row in self.rows if not row["errors"]]

    @property
    def error_rows(self) -> list[dict]:
        return [row for row in self.rows if row["errors"]]


def mapping_errors(mapping: dict, header: list[str] | None = None) -> list[str]:
    errors = []
    if not isinstance(mapping, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()
    ):
        return ["Column mapping must map target field names to CSV column names."]
    unknown = sorted(set(mapping) - set(TARGET_FIELDS))
    if unknown:
        errors.append(f"Unknown target fields in mapping: {', '.join(unknown)}.")
    missing = [name for name in REQUIRED_FIELDS if name not in mapping]
    if missing:
        errors.append(f"Mapping is missing required fields: {', '.join(missing)}.")
    if header is not None:
        absent = sorted({column for column in mapping.values() if column not in header})
        if absent:
            errors.append(f"Mapped columns not found in the header: {', '.join(absent)}.")
    return errors


def parse_inventory_csv(data: bytes, mapping: dict) -> ParsedImport:
    result = ParsedImport(
        file_sha256=hashlib.sha256(data).hexdigest(), mapping_sha256=canonical_sha256(mapping)
    )

    if len(data) > MAX_FILE_BYTES:
        result.file_errors.append(f"File is larger than {MAX_FILE_BYTES} bytes.")
        return result
    if b"\x00" in data:
        result.file_errors.append("File contains NUL bytes; it is not a UTF-8 text CSV.")
        return result
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        result.file_errors.append(f"File is not valid UTF-8 (byte offset {exc.start}). Re-save it as UTF-8.")
        return result
    text = text.removeprefix("﻿")

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
        if not header:
            result.file_errors.append("File has no header row.")
            return result
        result.header = header
        if any(not name.strip() for name in header):
            result.file_errors.append("Header contains an empty column name.")
        duplicates = sorted({name for name in header if header.count(name) > 1})
        if duplicates:
            result.file_errors.append(f"Header repeats column names: {', '.join(duplicates)}.")
        result.file_errors.extend(mapping_errors(mapping, header))
        if result.file_errors:
            return result

        first_row_for_id: dict[str, int] = {}
        for values in reader:
            if not values:
                continue  # csv yields [] only for a completely blank line.
            if len(result.rows) >= MAX_DATA_ROWS:
                result.file_errors.append(f"File has more than {MAX_DATA_ROWS} data rows.")
                return result
            row = _validate_row(reader.line_num, header, values, mapping, first_row_for_id)
            result.rows.append(row)
            first = first_row_for_id.get(row["values"].get("external_id") or "")
            if first is not None and first != row["row_number"]:
                original = next(r for r in result.rows if r["row_number"] == first)
                original["warnings"].append(f"external_id is repeated on row {row['row_number']}.")
    except csv.Error as exc:
        result.file_errors.append(f"CSV syntax error near line {reader.line_num}: {exc}.")
    return result


def _validate_row(line_number, header, values, mapping, first_row_for_id) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    if len(values) != len(header):
        errors.append(f"Expected {len(header)} columns, found {len(values)}.")
    raw = {name: (values[i] if i < len(values) else None) for i, name in enumerate(header)}
    if len(values) > len(header):
        raw["__extra_values__"] = values[len(header) :]

    mapped: dict[str, str | None] = {}
    for target, column in mapping.items():
        value = raw.get(column)
        mapped[target] = value if value is not None and value.strip() != "" else None
        if value is not None and len(value) > TARGET_FIELDS[target]:
            errors.append(f"{target} ({column}) is longer than {TARGET_FIELDS[target]} characters.")

    for target in REQUIRED_FIELDS:
        if mapped.get(target) is None:
            errors.append(f"{target} ({mapping[target]}) is required.")

    quantity = mapped.get("quantity")
    if quantity is not None and not QUANTITY_PATTERN.fullmatch(quantity.strip()):
        errors.append(f"quantity must be a whole number of zero or more; got {quantity!r}.")

    external_id = mapped.get("external_id")
    if external_id is not None:
        first = first_row_for_id.get(external_id)
        if first is not None:
            errors.append(
                f"Duplicate external_id {external_id!r}: also on row {first}. Remove the repeat, or give a "
                "genuine additional receipt its own ID."
            )
        else:
            first_row_for_id[external_id] = line_number

    return {"row_number": line_number, "raw": raw, "values": mapped, "errors": errors, "warnings": warnings}
