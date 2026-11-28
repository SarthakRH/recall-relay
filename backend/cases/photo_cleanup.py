"""Conservative, dry-run-first cleanup of photo quarantine and orphan derivative objects (T08).

Retention inputs from the master guide: rejected uploads and orphans 24 hours (§6.7); backup object
versions expire by 35 days and "object deletion is delayed by the backup retention window" (§6.7).

Decisions:
- Published derivatives (any photo's `object_key`; ready and attached photos): never deleted.
- Any object of a pending photo (processing or needing attention): retained for the job or retry.
- Quarantined original of a ready or attached photo: retained (retention of originals undecided).
- Recorded derivative never published, photo terminal, no active job, older than 24 h: eligible.
- Quarantined original of a failed photo: eligible only when it failed over 35 days ago **and** the
  operator states every retained backup was taken after the failure (`backups_taken_after`);
  otherwise retained and reported.
- Local object with no database row: retained and reported (backup safety cannot be established).

Why unpublished derivatives are safe: `object_key` is set only in the fenced publish and never
changes, so no committed state (live or backed up) ever named an orphan as usable evidence; a
restored pending photo would be reprocessed. A failed photo's original, by contrast, is named by
every backup taken while it was pending, and the backup system (T17) does not exist yet.

Execution rechecks each decision under the photo row lock, deletes the object, then marks the row
(`deleted_at` / `quarantine_deleted_at`), which releases its quota bytes. A missing object is
marked as already gone. Only `LocalStorage` can delete or list; other adapters are reported only.
"""

from dataclasses import asdict, dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from cases.models import PhotoDerivativeObject, PhotoEvidence
from cases.photo_processing import processing_dedupe_key
from common.storage import LocalStorage, StorageError, StoredObject
from jobs.models import Job

ORPHAN_GRACE = timedelta(hours=24)
BACKUP_RETENTION = timedelta(days=35)
_ACTIVE = (Job.Status.QUEUED, Job.Status.LEASED)


@dataclass
class Decision:
    store: str  # "quarantine" or "evidence"
    key: str
    size: int
    action: str  # "delete" or "retain"
    reason: str
    photo_id: str | None = None
    record_id: int | None = None
    outcome: str = "planned"


def _active_job(photo_id) -> bool:
    return Job.objects.filter(dedupe_key=processing_dedupe_key(photo_id), status__in=_ACTIVE).exists()


def _derivative_decision(record: PhotoDerivativeObject, photo: PhotoEvidence, now) -> tuple[str, str]:
    if (
        record.object_key == photo.object_key
        or PhotoEvidence.objects.filter(object_key=record.object_key).exists()
    ):
        return "retain", "published_derivative"
    if photo.status == PhotoEvidence.Status.PENDING or _active_job(photo.pk):
        return "retain", "photo_processing_or_needs_attention"
    if record.created_at > now - ORPHAN_GRACE:
        return "retain", "within_24h_orphan_grace"
    return "delete", "unpublished_orphan_derivative"


def _quarantine_decision(photo: PhotoEvidence, now, backups_taken_after) -> tuple[str, str]:
    if photo.status == PhotoEvidence.Status.PENDING or _active_job(photo.pk):
        return "retain", "photo_processing_or_needs_attention"
    if photo.status == PhotoEvidence.Status.READY:
        return "retain", "original_of_ready_photo_retention_undecided"
    if photo.failed_at is None:
        return "retain", "failure_time_unknown"
    if photo.failed_at > now - BACKUP_RETENTION:
        return "retain", "within_35d_backup_retention_window"
    if backups_taken_after is None or backups_taken_after <= photo.failed_at:
        return "retain", "backup_safety_not_established"
    return "delete", "failed_upload_original_past_backup_window"


def plan(*, quarantine, evidence, now=None, backups_taken_after=None) -> list[Decision]:
    now = now or timezone.now()
    decisions = []
    for record in PhotoDerivativeObject.objects.filter(deleted_at__isnull=True).select_related("photo"):
        action, reason = _derivative_decision(record, record.photo, now)
        decisions.append(
            Decision("evidence", record.object_key, record.object_size, action, reason,
                     str(record.photo_id), record.pk)
        )  # fmt: skip
    for photo in PhotoEvidence.objects.exclude(quarantine_key="").filter(quarantine_deleted_at__isnull=True):
        action, reason = _quarantine_decision(photo, now, backups_taken_after)
        decisions.append(
            Decision("quarantine", photo.quarantine_key, photo.quarantine_size, action, reason, str(photo.pk))
        )
    decisions += _untracked(quarantine, evidence)
    return decisions


def _untracked(quarantine, evidence) -> list[Decision]:
    known = set(PhotoEvidence.objects.exclude(quarantine_key="").values_list("quarantine_key", flat=True))
    known |= set(PhotoEvidence.objects.exclude(object_key="").values_list("object_key", flat=True))
    known |= set(PhotoDerivativeObject.objects.values_list("object_key", flat=True))
    found = []
    for name, storage in (("quarantine", quarantine), ("evidence", evidence)):
        if not isinstance(storage, LocalStorage):
            found.append(Decision(name, "*", 0, "retain", "listing_unsupported_for_this_adapter"))
            continue
        for path in sorted((storage.root / "objects").iterdir()):
            key = f"objects/{path.name}"
            if key not in known:
                found.append(
                    Decision(
                        name, key, path.stat().st_size, "retain", "untracked_backup_safety_not_established"
                    )
                )
    return found


def _delete(storage, key: str, size: int) -> None:
    if not isinstance(storage, LocalStorage):
        raise StorageError("Deletion is supported only for local storage at this stage.")
    storage.delete(StoredObject(key=key, size=size, sha256="0" * 64))


def execute(decisions, *, quarantine, evidence, backups_taken_after=None) -> list[Decision]:
    """Delete only re-confirmed `delete` decisions; everything else is reported unchanged."""
    for decision in decisions:
        if decision.action != "delete":
            decision.outcome = "retained"
            continue
        now = timezone.now()
        try:
            with transaction.atomic():
                photo = PhotoEvidence.objects.select_for_update().get(pk=decision.photo_id)
                if decision.store == "evidence":
                    record = PhotoDerivativeObject.objects.select_for_update().get(pk=decision.record_id)
                    action, reason = (
                        ("retain", "already_deleted")
                        if record.deleted_at
                        else _derivative_decision(record, photo, now)
                    )
                else:
                    action, reason = _quarantine_decision(photo, now, backups_taken_after)
                    if photo.quarantine_deleted_at or photo.quarantine_key != decision.key:
                        action, reason = "retain", "already_deleted_or_changed"
                if action != "delete":
                    decision.action, decision.reason, decision.outcome = action, reason, "retained_on_recheck"
                    continue
                _delete(
                    quarantine if decision.store == "quarantine" else evidence, decision.key, decision.size
                )
                if decision.store == "evidence":
                    record.deleted_at = now
                    record.save(update_fields=["deleted_at"])
                else:
                    photo.quarantine_deleted_at = now
                    photo.save(update_fields=["quarantine_deleted_at"])
                decision.outcome = "deleted"
        except StorageError:
            decision.outcome = "delete_failed_retained"
    return decisions


def summary(decisions) -> dict:
    counts: dict = {}
    for d in decisions:
        counts[f"{d.action}:{d.reason}"] = counts.get(f"{d.action}:{d.reason}", 0) + 1
    return {"counts": counts, "decisions": [asdict(d) for d in decisions]}
