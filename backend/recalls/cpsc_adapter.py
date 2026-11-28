"""CPSC Recalls API response adapter: bounded parsing, normalization and revision identity (T09).

Independent of storage, jobs and the network (master guide §7.7). It turns one saved HTTP
response into validated notices, or fails with a coded `CpscResponseError`. It never fetches the
URLs a notice contains; they are data.

Recorded behavior this relies on (`evaluation/manifests/t00-fixtures.json`, retrieved
2026-09-27): `GET https://www.saferproducts.gov/RestWebServices/Recall?format=json&...` answered
HTTP 200, `application/json; charset=utf-8`, with a top-level JSON array of recall objects.
Date-filter parameters, empty-window responses and error bodies are not yet recorded; the
retrieval checkpoint must confirm them before relying on this adapter for coverage.

Revision identity:
- A notice is identified by `RecallID` (the source's record ID). `RecallNumber` is kept but may
  change on an amended record.
- `record_sha256` hashes the record exactly as received (all fields, canonical JSON).
- `content_hash` decides unchanged versus amended. It covers every source field, including ones
  this adapter does not know, except `LastPublishDate`: a publish-date bump with identical
  content is not an amendment. Strings are Unicode-NFC with whitespace runs collapsed, and lists
  are order-insensitive, so formatting or reordering noise does not create a false revision.
"""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

from common.identifiers import canonical_sha256

ADAPTER_VERSION = "cpsc-adapter-1"
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_RECORDS = 5000
MAX_NESTING = 20

# Fields every usable notice needs, with the JSON type observed in the saved response.
ESSENTIAL_FIELDS = {
    "RecallID": int,
    "RecallNumber": str,
    "Title": str,
    "Description": str,
    "LastPublishDate": str,
}
# Optional fields seen in the saved response: absent or null is allowed, any other type fails.
KNOWN_OPTIONAL_FIELDS = {
    "RecallDate": str,
    "URL": str,
    "ConsumerContact": str,
    "SoldAtLabel": str,
    "Products": list,
    "Inconjunctions": list,
    "Images": list,
    "Injuries": list,
    "Manufacturers": list,
    "Retailers": list,
    "Importers": list,
    "Distributors": list,
    "ManufacturerCountries": list,
    "ProductUPCs": list,
    "Hazards": list,
    "Remedies": list,
    "RemedyOptions": list,
}
EXCLUDED_FROM_CONTENT_HASH = frozenset({"LastPublishDate"})
_SOURCE_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


class CpscResponseError(ValueError):
    """The whole response is rejected; nothing from it may be stored or advance a watermark."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Provenance:
    source_url: str
    retrieved_at: datetime
    http_status: int
    content_type: str
    byte_length: int
    payload_sha256: str
    adapter_version: str = ADAPTER_VERSION


@dataclass(frozen=True)
class CpscNotice:
    source_id: str  # str(RecallID)
    recall_number: str
    title: str
    description: str
    recall_date: date | None
    last_publish_date: date
    notice_url: str  # Data only; never fetched by the adapter.
    original: dict  # The record exactly as received, every field kept.
    record_sha256: str
    content_hash: str
    position: int  # Index in the response array.
    unexpected_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class CpscResponse:
    provenance: Provenance
    notices: tuple[CpscNotice, ...]
    exact_duplicates: int = 0  # Identical repeats of a record in the same response, dropped.
    warnings: tuple[str, ...] = field(default_factory=tuple)


def parse_response(
    raw: bytes,
    *,
    source_url: str,
    retrieved_at: datetime,
    http_status: int = 200,
    content_type: str = "application/json; charset=utf-8",
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_records: int = MAX_RECORDS,
) -> CpscResponse:
    """Validate and normalize one CPSC JSON response. Raises CpscResponseError; never truncates."""
    if retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware")
    if http_status != 200:
        raise CpscResponseError("http_status", f"expected HTTP 200, got {http_status}")
    if len(raw) > max_bytes:
        raise CpscResponseError("too_large", f"{len(raw)} bytes exceeds the {max_bytes}-byte limit")
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise CpscResponseError("not_json_content_type", f"content type {content_type!r} is not JSON")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CpscResponseError("not_utf8", "response is not UTF-8") from exc
    stripped = text.lstrip("﻿ \t\r\n")
    if stripped.startswith("<"):
        raise CpscResponseError("html_body", "response body is HTML or XML despite the JSON content type")
    try:
        data = json.loads(stripped, object_pairs_hook=_reject_duplicate_keys)
    except _DuplicateKey as exc:
        raise CpscResponseError("duplicate_key", f"a JSON object repeats the key {exc.args[0]!r}") from exc
    except (json.JSONDecodeError, RecursionError) as exc:
        raise CpscResponseError("invalid_json", f"response is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise CpscResponseError("not_array", f"top level is {type(data).__name__}, not an array of recalls")
    if len(data) > max_records:
        raise CpscResponseError("too_many_records", f"{len(data)} records exceed the {max_records} limit")

    provenance = Provenance(
        source_url=source_url,
        retrieved_at=retrieved_at,
        http_status=http_status,
        content_type=content_type,
        byte_length=len(raw),
        payload_sha256=canonical_bytes_sha256(raw),
    )
    by_id: dict[str, CpscNotice] = {}
    duplicates = 0
    numbers: dict[str, str] = {}
    warnings = []
    for position, record in enumerate(data):
        notice = _parse_record(record, position)
        earlier = by_id.get(notice.source_id)
        if earlier is not None:
            if earlier.record_sha256 != notice.record_sha256:
                raise CpscResponseError(
                    "conflicting_duplicate",
                    f"RecallID {notice.source_id} appears at {earlier.position} and {position}"
                    " with different content",
                )
            duplicates += 1
            continue
        other = numbers.setdefault(notice.recall_number, notice.source_id)
        if other != notice.source_id:
            warnings.append(
                f"RecallNumber {notice.recall_number} is used by RecallIDs {other} and {notice.source_id}"
            )
        by_id[notice.source_id] = notice
    return CpscResponse(provenance, tuple(by_id.values()), duplicates, tuple(warnings))


def classify(previous_content_hash: str | None, notice: CpscNotice) -> str:
    """'new' (no earlier revision), 'unchanged' or 'amended'."""
    if previous_content_hash is None:
        return "new"
    return "unchanged" if previous_content_hash == notice.content_hash else "amended"


def changed_fields(previous_original: dict, notice: CpscNotice) -> list[str]:
    """Top-level source fields whose normalized content differs: the reason for an amendment."""
    names = (set(previous_original) | set(notice.original)) - EXCLUDED_FROM_CONTENT_HASH
    return sorted(
        name
        for name in names
        if _normalize(previous_original.get(name)) != _normalize(notice.original.get(name))
    )


def content_hash(record: dict) -> str:
    return canonical_sha256(
        {name: _normalize(value) for name, value in record.items() if name not in EXCLUDED_FROM_CONTENT_HASH}
    )


def canonical_bytes_sha256(raw: bytes) -> str:
    """SHA-256 of the response bytes exactly as received (not re-serialized)."""
    return hashlib.sha256(raw).hexdigest()


class _DuplicateKey(Exception):
    pass


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(key)
        result[key] = value
    return result


def _parse_record(record, position: int) -> CpscNotice:
    where = f"record {position}"
    if not isinstance(record, dict):
        raise CpscResponseError("record_not_object", f"{where} is {type(record).__name__}, not an object")
    for name, kind in ESSENTIAL_FIELDS.items():
        value = record.get(name)
        if not _is_type(value, kind) or (kind is str and not value.strip()) or (kind is int and value <= 0):
            raise CpscResponseError(
                "missing_essential_field", f"{where}: {name} is missing, empty or not {kind.__name__}"
            )
    for name, kind in KNOWN_OPTIONAL_FIELDS.items():
        value = record.get(name)
        if value is not None and not _is_type(value, kind):
            raise CpscResponseError(
                "unexpected_type", f"{where}: {name} is {type(value).__name__}, not {kind.__name__}"
            )
    if _depth(record) > MAX_NESTING:
        raise CpscResponseError("too_deep", f"{where} is nested more than {MAX_NESTING} levels")
    last_publish = _source_date(record["LastPublishDate"], where, "LastPublishDate")
    recall_date = (
        _source_date(record["RecallDate"], where, "RecallDate") if record.get("RecallDate") else None
    )
    known = set(ESSENTIAL_FIELDS) | set(KNOWN_OPTIONAL_FIELDS)
    return CpscNotice(
        source_id=str(record["RecallID"]),
        recall_number=record["RecallNumber"].strip(),
        title=record["Title"],
        description=record["Description"],
        recall_date=recall_date,
        last_publish_date=last_publish,
        notice_url=record.get("URL") or "",
        original=record,
        record_sha256=canonical_sha256(record),
        content_hash=content_hash(record),
        position=position,
        unexpected_fields=tuple(sorted(set(record) - known)),
    )


def _is_type(value, kind) -> bool:
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, kind)


def _source_date(value: str, where: str, name: str) -> date:
    """The source writes local dates as 'YYYY-MM-DDT00:00:00' without a zone; keep the date only."""
    if not _SOURCE_DATETIME.fullmatch(value):
        raise CpscResponseError("bad_date", f"{where}: {name} {value!r} is not YYYY-MM-DDTHH:MM:SS")
    try:
        return datetime.fromisoformat(value).date()
    except ValueError as exc:
        raise CpscResponseError("bad_date", f"{where}: {name} {value!r} is not a real date") from exc


def _depth(value, level: int = 1) -> int:
    if isinstance(value, dict):
        return max([_depth(v, level + 1) for v in value.values()], default=level)
    if isinstance(value, list):
        return max([_depth(v, level + 1) for v in value], default=level)
    return level


def _normalize(value):
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).split())
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        items = [_normalize(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
    return value
