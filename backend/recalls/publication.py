"""Publishing a recall's current content (T09/T10 integration).

A publication is the identity of one current-content transition; a revision is the identity of
one content. Every actual change of current content, including a return to earlier content
(A -> B -> A), creates the next generation and, for feed ingestion, one re-screen job keyed by
that publication. An identical repeat only advances `Recall.current_observed_at`.

Callers hold the recall row lock (`select_for_update`) inside the transaction that also stores
the revision, so the publication, the current pointers and the re-screen job commit together.
"""

import uuid

from django.db.models import Max

from jobs.queue import enqueue
from recalls.models import Recall, RecallPublication

RESCREEN_KIND = "cases.rescreen_recall_revision"  # Handler: cases.rescreen (T10).


def rescreen_dedupe_key(publication_id) -> str:
    return f"recall-rescreen:{publication_id}"


def batch_dedupe_key(publication_id, after) -> str:
    return f"recall-rescreen:{publication_id}:after:{after}"


def rescreen_payload(publication: RecallPublication) -> dict:
    return {
        "recall_id": str(publication.recall_id),
        "revision_id": str(publication.revision_id),
        "publication_id": str(publication.id),
        "generation": publication.generation,
    }


def publish(recall: Recall, revision, *, observed_at, feed_response=None, rescreen=True) -> RecallPublication:
    """Make `revision` current as the next generation. Refuses a no-op transition."""
    if revision.recall_id != recall.pk:
        raise ValueError("revision belongs to another recall")
    if recall.current_revision_id == revision.pk:
        raise ValueError("revision is already current; record an observation instead")
    latest = recall.publications.aggregate(top=Max("generation"))["top"] or 0
    publication = RecallPublication(
        id=uuid.uuid4(),
        recall=recall,
        generation=latest + 1,
        revision=revision,
        previous_publication_id=recall.current_publication_id,
        previous_revision_id=recall.current_revision_id,
        observed_at=observed_at,
        feed_response=feed_response,
    )
    if rescreen:
        publication.rescreen_job, _ = enqueue(
            RESCREEN_KIND, rescreen_payload(publication), dedupe_key=rescreen_dedupe_key(publication.id)
        )
    publication.save()
    recall.current_revision = revision
    recall.current_publication = publication
    recall.current_observed_at = observed_at
    return publication


def observe_current(recall: Recall, observed_at) -> bool:
    """An identical repeat of the current content: only the latest observation time moves forward."""
    if recall.current_observed_at is None or observed_at > recall.current_observed_at:
        recall.current_observed_at = observed_at
        return True
    return False
