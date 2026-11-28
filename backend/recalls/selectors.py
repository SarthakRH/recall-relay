"""Reads for public recall data. Recalls are global and carry no tenant evidence."""

import uuid

from django.db.models import QuerySet

from recalls.extraction import EXTRACTOR_VERSION, extract_identifiers
from recalls.matching import NoticeFacts, NoticeIdentifier
from recalls.models import Recall, RecallRevision


def current_revisions(limit: int = 500) -> QuerySet[RecallRevision]:
    ids = Recall.objects.exclude(current_revision__isnull=True).values("current_revision_id")
    return (
        RecallRevision.objects.filter(id__in=ids)
        .select_related("recall")
        .order_by("recall__recall_number")[:limit]
    )


def notice_facts(revision: RecallRevision) -> NoticeFacts:
    record = revision.original_record
    identifiers = [
        NoticeIdentifier(
            id=str(i.id),
            kind=i.kind,
            value_raw=i.value_raw,
            value_norm=i.value_norm,
            source_field=i.source_field,
            span_start=i.span_start,
            span_end=i.span_end,
            quote=i.quote,
            qualifier=i.qualifier,
            range_wording=i.range_wording,
        )
        for i in revision.identifiers.order_by("source_field", "span_start")
    ]
    if revision.extractor_version != EXTRACTOR_VERSION:
        # Existing notice rows are immutable. Recover only the new short model spans for fresh screening.
        spans = {(i.kind, i.source_field, i.span_start) for i in identifiers}
        for i in extract_identifiers(record):
            key = (i.kind, i.source_field, i.span_start)
            if i.kind == "model" and len(i.value_raw) == 3 and key not in spans:
                derived_id = uuid.uuid5(revision.id, f"{i.kind}:{i.source_field}:{i.span_start}")
                identifiers.append(NoticeIdentifier(id=str(derived_id), **vars(i)))
        identifiers.sort(key=lambda item: (item.source_field, item.span_start))
    return NoticeFacts(
        title=revision.title,
        description=revision.description,
        product_names=tuple((p or {}).get("Name") or "" for p in record.get("Products") or []),
        identifiers=tuple(identifiers),
    )
