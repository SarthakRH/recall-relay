"""Load CPSC recall payloads into immutable revisions. The fixture adapter stands in for T09's feed."""

import hashlib
import json
from datetime import date, datetime

from django.db import transaction

from common.identifiers import canonical_sha256
from recalls.extraction import EXTRACTOR_VERSION, extract_identifiers
from recalls.models import Recall, RecallIdentifier, RecallRevision
from recalls.publication import publish

REQUIRED_RECORD_FIELDS = ("RecallID", "RecallNumber", "Description", "Title")


class InvalidRecallPayload(ValueError):
    pass


def _date_only(value) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value)).date()


def ingest_cpsc_payload(
    raw_bytes: bytes, *, source_url: str, retrieved_at: datetime, payload_label: str
) -> dict:
    """Validate the whole payload first, then store new revisions. Unchanged records are skipped."""
    try:
        records = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidRecallPayload(f"Payload is not UTF-8 JSON: {exc}") from exc
    if not isinstance(records, list) or not records:
        raise InvalidRecallPayload("Payload must be a non-empty JSON array of recall records.")
    for position, record in enumerate(records):
        missing = [
            name for name in REQUIRED_RECORD_FIELDS if not isinstance(record, dict) or not record.get(name)
        ]
        if missing:
            raise InvalidRecallPayload(
                f"Record {position} is missing essential fields: {', '.join(missing)}."
            )

    payload_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    summary = {"records": len(records), "revisions_created": 0, "unchanged": 0, "identifiers_created": 0}
    with transaction.atomic():
        for record in records:
            created, identifier_count = _store_record(
                record, payload_sha256, source_url, retrieved_at, payload_label
            )
            summary["revisions_created" if created else "unchanged"] += 1
            summary["identifiers_created"] += identifier_count
    return summary


def _store_record(record, payload_sha256, source_url, retrieved_at, payload_label):
    recall, _ = Recall.objects.select_for_update().get_or_create(
        source=Recall.Source.CPSC,
        external_id=str(record["RecallID"]),
        defaults={"recall_number": str(record["RecallNumber"])},
    )
    content_hash = canonical_sha256(record)
    if RecallRevision.objects.filter(recall=recall, content_hash=content_hash).exists():
        return False, 0

    latest = recall.revisions.order_by("-revision").first()
    revision = RecallRevision.objects.create(
        recall=recall,
        revision=(latest.revision + 1) if latest else 1,
        content_hash=content_hash,
        original_record=record,
        payload_sha256=payload_sha256,
        payload_label=payload_label,
        source_url=source_url,
        retrieved_at=retrieved_at,
        recall_date=_date_only(record.get("RecallDate")),
        last_publish_date=_date_only(record.get("LastPublishDate")),
        title=record["Title"],
        description=record["Description"],
        notice_url=record.get("URL") or "",
        extractor_version=EXTRACTOR_VERSION,
    )
    identifiers = extract_identifiers(record)
    RecallIdentifier.objects.bulk_create(
        [
            RecallIdentifier(revision=revision, extractor_version=EXTRACTOR_VERSION, **vars(identifier))
            for identifier in identifiers
        ]
    )
    # Fixture loads publish without a re-screen job; screening stays the explicit workspace action.
    publish(recall, revision, observed_at=retrieved_at, rescreen=False)
    recall.recall_number = str(record["RecallNumber"])
    recall.save(
        update_fields=[
            "current_revision",
            "current_publication",
            "current_observed_at",
            "recall_number",
            "updated_at",
        ]
    )
    return True, len(identifiers)
