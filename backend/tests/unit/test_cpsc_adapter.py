"""T09 CPSC adapter: bounded parsing, provenance, explicit failures, unchanged versus amended.

Uses the saved public fixture read-only (verified against its manifest hash) and SYNTHETIC
variants built in memory from it. No network, no database.
"""

import copy
import hashlib
import json
import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.conf import settings

from recalls import cpsc_adapter as cpsc

ROOT = Path(settings.REPO_ROOT)
MANIFEST = json.loads((ROOT / "evaluation/manifests/t00-fixtures.json").read_text(encoding="utf-8"))
ENTRY = next(f for f in MANIFEST["public_fixtures"] if f["fixture_id"] == "PUB-CPSC-25036")
RETRIEVED = datetime.fromisoformat(ENTRY["retrieved_at_utc"].replace("Z", "+00:00"))


@pytest.fixture(scope="module")
def public_bytes() -> bytes:
    raw = (ROOT / ENTRY["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest().upper() == ENTRY["sha256"] and len(raw) == ENTRY["bytes"]
    return raw


def parse(raw: bytes, **kwargs):
    kwargs.setdefault("source_url", ENTRY["retrieval_url"])
    kwargs.setdefault("retrieved_at", RETRIEVED)
    return cpsc.parse_response(raw, **kwargs)


def synthetic(public_bytes: bytes, change=None) -> bytes:
    """A SYNTHETIC response derived from the public record (never written to the fixture)."""
    records = json.loads(public_bytes)
    if change is not None:
        change(records[0])
    return json.dumps(records).encode("utf-8")


def single(raw: bytes, **kwargs) -> cpsc.CpscNotice:
    (notice,) = parse(raw, **kwargs).notices
    return notice


# --- The saved public response ---------------------------------------------------------------


def test_public_fixture_is_parsed_with_every_source_field_and_its_provenance(public_bytes):
    response = parse(public_bytes, http_status=ENTRY["http_status"], content_type=ENTRY["content_type"])
    (notice,) = response.notices

    assert notice.original == json.loads(public_bytes)[0]  # Nothing dropped or rewritten.
    assert (notice.source_id, notice.recall_number) == ("10086", "25036")
    assert notice.recall_date.isoformat() == ENTRY["recall_date"]
    assert notice.last_publish_date.isoformat() == ENTRY["last_publish_date"]
    assert notice.notice_url == ENTRY["notice_url"]
    assert notice.unexpected_fields == ()
    provenance = response.provenance
    assert provenance.payload_sha256 == ENTRY["sha256"].lower()
    assert provenance.byte_length == ENTRY["bytes"] and provenance.source_url == ENTRY["retrieval_url"]
    assert provenance.retrieved_at == RETRIEVED and provenance.adapter_version == cpsc.ADAPTER_VERSION
    assert response.exact_duplicates == 0 and response.warnings == ()


def test_reparsing_identical_bytes_is_unchanged(public_bytes):
    first, again = single(public_bytes), single(public_bytes)

    assert (first.record_sha256, first.content_hash) == (again.record_sha256, again.content_hash)
    assert cpsc.classify(None, first) == "new"
    assert cpsc.classify(first.content_hash, again) == "unchanged"


# --- Unchanged versus amended (SYNTHETIC variants) ---------------------------------------------


def test_synthetic_publish_date_bump_alone_is_not_an_amendment(public_bytes):
    original = single(public_bytes)
    bumped = single(synthetic(public_bytes, lambda r: r.update(LastPublishDate="2024-12-02T00:00:00")))

    assert bumped.record_sha256 != original.record_sha256  # The received bytes did change...
    assert cpsc.classify(original.content_hash, bumped) == "unchanged"  # ...the notice did not.
    assert bumped.last_publish_date.isoformat() == "2024-12-02"


def test_synthetic_whitespace_unicode_form_and_list_order_noise_is_unchanged(public_bytes):
    original = single(public_bytes)

    def noise(record):
        record["Title"] = "  " + record["Title"].replace(" ", "  ") + "\n"
        record["Images"] = list(reversed(record["Images"]))
        record["Description"] = record["Description"].replace("é", "é")  # NFD form if present.

    assert cpsc.classify(original.content_hash, single(synthetic(public_bytes, noise))) == "unchanged"


@pytest.mark.parametrize(
    ("change", "expected_fields"),
    [
        (
            lambda r: r["Remedies"][0].update(Name="Stop using the heater and contact Govee for a repair."),
            ["Remedies"],
        ),
        (lambda r: r["ProductUPCs"].append({"UPC": "000000000000"}), ["ProductUPCs"]),
        (lambda r: r.update(RecallNumber="25036A"), ["RecallNumber"]),
        (lambda r: r.update(Description=r["Description"].replace("H7135", "H7135, H7136")), ["Description"]),
        (lambda r: r.update(NewSourceField="added upstream"), ["NewSourceField"]),
    ],
    ids=["remedy", "upc_added", "recall_number", "model_added", "unknown_field_added"],
)
def test_synthetic_amendments_are_detected_with_the_changed_fields(public_bytes, change, expected_fields):
    original = single(public_bytes)
    amended = single(synthetic(public_bytes, change))

    assert amended.source_id == original.source_id  # Same notice, identified by RecallID.
    assert cpsc.classify(original.content_hash, amended) == "amended"
    assert cpsc.changed_fields(original.original, amended) == expected_fields


def test_unknown_source_fields_are_kept_and_reported(public_bytes):
    notice = single(synthetic(public_bytes, lambda r: r.update(NewSourceField="added upstream")))

    assert notice.original["NewSourceField"] == "added upstream"
    assert notice.unexpected_fields == ("NewSourceField",)


# --- Multiple records, duplicates and empty windows (SYNTHETIC) --------------------------------


def two_records(public_bytes, second_change=None) -> bytes:
    records = json.loads(public_bytes)
    second = copy.deepcopy(records[0])
    if second_change is not None:
        second_change(second)
    return json.dumps(records + [second]).encode("utf-8")


def test_an_exact_duplicate_record_in_one_response_is_dropped_and_counted(public_bytes):
    response = parse(two_records(public_bytes))

    assert len(response.notices) == 1 and response.exact_duplicates == 1


def test_a_reused_recall_number_is_reported_not_merged(public_bytes):
    response = parse(two_records(public_bytes, lambda r: r.update(RecallID=99999)))

    assert [n.source_id for n in response.notices] == ["10086", "99999"]
    assert response.warnings == ("RecallNumber 25036 is used by RecallIDs 10086 and 99999",)


def test_an_empty_array_is_valid_but_carries_no_coverage_claim():
    response = parse(b"[]")

    assert response.notices == () and response.provenance.byte_length == 2
    # Whether an empty window is plausible is for the caller's coverage checks (§7.7 step 6).


# --- Explicit failures -------------------------------------------------------------------------


def record_change(change):
    return lambda public: synthetic(public, change)


FAILURES = {
    "http_status": (lambda public: public, {"http_status": 503}),
    "not_json_content_type": (lambda public: public, {"content_type": "text/html; charset=utf-8"}),
    "html_body": (lambda public: b"<!DOCTYPE html><html><body>Service unavailable</body></html>", {}),
    "not_utf8": (lambda public: public.replace(b"Govee", b"Gov\xff", 1), {}),
    "invalid_json": (lambda public: public[:-10], {}),
    "duplicate_key": (
        lambda public: public.replace(b'"RecallID":10086,', b'"RecallID":10086,"RecallID":1,', 1),
        {},
    ),
    "not_array": (lambda public: b'{"Message":"An error has occurred."}', {}),
    "too_large": (lambda public: public, {"max_bytes": 1000}),
    "too_many_records": (
        lambda public: two_records(public, lambda r: r.update(RecallID=2)),
        {"max_records": 1},
    ),
    "record_not_object": (lambda public: b'["10086"]', {}),
    "missing_id": (record_change(lambda r: r.pop("RecallID")), {}),
    "string_id": (record_change(lambda r: r.update(RecallID="10086")), {}),
    "boolean_id": (record_change(lambda r: r.update(RecallID=True)), {}),
    "empty_title": (record_change(lambda r: r.update(Title="   ")), {}),
    "missing_publish_date": (record_change(lambda r: r.pop("LastPublishDate")), {}),
    "products_not_list": (record_change(lambda r: r.update(Products={"Name": "x"})), {}),
    "bad_date_format": (record_change(lambda r: r.update(RecallDate="11/07/2024")), {}),
    "impossible_date": (record_change(lambda r: r.update(LastPublishDate="2024-02-30T00:00:00")), {}),
    "conflicting_duplicate": (lambda public: two_records(public, lambda r: r.update(Title="Different")), {}),
    "too_deep": (record_change(lambda r: r.update(Products=[{"a": json.loads("[" * 25 + "]" * 25)}])), {}),
}
EXPECTED_CODE = {
    "missing_id": "missing_essential_field",
    "string_id": "missing_essential_field",
    "boolean_id": "missing_essential_field",
    "empty_title": "missing_essential_field",
    "missing_publish_date": "missing_essential_field",
    "products_not_list": "unexpected_type",
    "bad_date_format": "bad_date",
    "impossible_date": "bad_date",
}


@pytest.mark.parametrize("case", sorted(FAILURES))
def test_malformed_or_misleading_responses_fail_explicitly(public_bytes, case):
    build, kwargs = FAILURES[case]

    with pytest.raises(cpsc.CpscResponseError) as failure:
        parse(build(public_bytes), **kwargs)
    assert failure.value.code == EXPECTED_CODE.get(case, case)


def test_retrieval_time_must_be_timezone_aware(public_bytes):
    with pytest.raises(ValueError, match="timezone-aware"):
        parse(public_bytes, retrieved_at=datetime(2026, 9, 27, 20, 56, 40))


def test_parsing_never_opens_a_network_connection(public_bytes, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the adapter must not fetch anything, including notice URLs")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert single(public_bytes).notice_url.startswith("https://www.cpsc.gov/")
    assert RETRIEVED.tzinfo == UTC
