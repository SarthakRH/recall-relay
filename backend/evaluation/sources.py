"""Load frozen fixtures into the real matcher inputs. Files are read, never modified."""

import csv
import io
import json
from pathlib import Path

from common.identifiers import normalize_identifier
from recalls.extraction import extract_identifiers
from recalls.matching import InventoryFacts, NoticeFacts, NoticeIdentifier

SYNTHETIC_LABEL = "SYNTHETIC DEMO DATA - NOT REAL STOCK"
REQUIRED_COLUMNS = {"row_ref", "data_origin", "brand_on_record", "label_model"}


class FixtureRejected(Exception):
    """The fixture cannot be screened. Rejection is not a no-match result."""


def load_notice(path: Path) -> NoticeFacts:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise FixtureRejected("UTF-8 BOM is not allowed")
    try:
        payload = json_payload(raw)
    except FixtureRejected:
        raise
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
        raise FixtureRejected("notice must be a one-record JSON list")
    record = payload[0]
    number = record.get("RecallNumber")
    if not isinstance(number, str) or not number.strip():
        raise FixtureRejected("notice has no recall number")
    if not isinstance(record.get("Title"), str) or not isinstance(record.get("Description"), str):
        raise FixtureRejected("notice is missing title or description")
    return NoticeFacts(
        title=record["Title"],
        description=record["Description"],
        product_names=tuple((product or {}).get("Name") or "" for product in record.get("Products") or []),
        identifiers=tuple(
            NoticeIdentifier(id=f"id-{index}", **vars(identifier))
            for index, identifier in enumerate(extract_identifiers(record))
        ),
    )


def json_payload(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FixtureRejected("notice is not UTF-8 JSON") from exc


def load_rows(path: Path) -> list[dict]:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise FixtureRejected("UTF-8 BOM is not allowed")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FixtureRejected("inventory file is not UTF-8") from exc
    if SYNTHETIC_LABEL not in text:
        raise FixtureRejected("synthetic inventory label is missing")
    try:
        rows = list(csv.DictReader(io.StringIO(text)))
    except csv.Error as exc:
        raise FixtureRejected(f"malformed CSV: {exc}") from exc
    if not rows or not REQUIRED_COLUMNS <= set(rows[0]):
        raise FixtureRejected("inventory CSV is missing identifier columns or rows")
    for row in rows:
        if not (row.get("row_ref") or "").strip() or row.get("data_origin") is None:
            raise FixtureRejected("malformed CSV: a row could not be split")
        if any(value is not None and ("\n" in value or "\r" in value) for value in row.values()):
            raise FixtureRejected("malformed CSV: a quoted field is not closed")
    return rows


def _present(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    return str(value)


def facts_from_row(row: dict) -> InventoryFacts:
    """Use the T00 column mapping: label model, then supplier invoice model."""
    brand = _present(row.get("brand_on_record"))
    model = _present(row.get("label_model"))
    alternate = _present(row.get("supplier_invoice_model"))
    upc = _present(row.get("upc"))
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
        date_code_raw=_present(row.get("date_code")),
        lot_code_raw=_present(row.get("lot_code")),
    )
