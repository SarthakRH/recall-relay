"""Scoped pending-photo transitions and verified private content reads (T08)."""

import re

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from accounts.models import Role
from cases.models import Case, Evidence, PhotoEvidence
from cases.photo_processing import processing_dedupe_key
from cases.selectors import get_case
from common.pagination import paginate
from common.scoping import TenantContext, get_active_membership, get_scoped_or_404
from common.storage import ObjectStorage, StorageError, StoredObject, validate_reference
from jobs.models import Job

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class PhotoUnavailable(APIException):
    status_code = 503
    default_detail = "Photo content is unavailable."
    default_code = "photo_unavailable"


def _current_context(ctx: TenantContext) -> TenantContext:
    membership = get_active_membership(ctx.user, ctx.tenant.pk)
    if membership is None:
        raise PermissionDenied("No active workspace membership.", code="no_active_membership")
    return TenantContext(user=ctx.user, tenant=membership.tenant, membership=membership)


def _photo(ctx: TenantContext, case_id, photo_id) -> PhotoEvidence:
    case = get_case(ctx, case_id)
    return get_scoped_or_404(PhotoEvidence.objects.filter(case=case), ctx, photo_id)


def _reference(photo: PhotoEvidence) -> StoredObject:
    return StoredObject(
        key=photo.object_key,
        size=photo.object_size,
        sha256=photo.object_sha256,
        version_id=photo.object_version_id or None,
    )


def create_pending_photo(
    ctx: TenantContext, case_id, *, reference: StoredObject, original_sha256: str, media_type: str
) -> PhotoEvidence:
    """Record a private sanitized derivative from a later trusted processing step."""
    current = _current_context(ctx)
    if not current.has_role(Role.OPERATOR):
        raise PermissionDenied("Operator role required.", code="role_required")
    case = get_case(current, case_id)
    try:
        validate_reference(reference)
    except StorageError as exc:
        raise ValidationError("Invalid private object reference.") from exc
    if reference.size == 0 or not isinstance(original_sha256, str) or not _SHA256.fullmatch(original_sha256):
        raise ValidationError("Invalid photo hashes or size.")
    if media_type not in PhotoEvidence.MediaType.values:
        raise ValidationError("Unsupported photo type.")
    return PhotoEvidence.objects.create(
        tenant=current.tenant,
        case=case,
        created_by=current.user,
        original_sha256=original_sha256,
        object_key=reference.key,
        object_size=reference.size,
        object_sha256=reference.sha256,
        object_version_id=reference.version_id or "",
        media_type=media_type,
    )


def mark_photo_ready(ctx: TenantContext, case_id, photo_id, storage: ObjectStorage) -> PhotoEvidence:
    """Publish a pending photo only after the private adapter verifies its bytes."""
    current = _current_context(ctx)
    if not current.has_role(Role.OPERATOR):
        raise PermissionDenied("Operator role required.", code="role_required")
    unavailable = False
    with transaction.atomic():
        photo = _photo(current, case_id, photo_id)
        photo = PhotoEvidence.objects.select_for_update().get(pk=photo.pk)
        if photo.status != PhotoEvidence.Status.PENDING:
            raise ValidationError("Photo is no longer pending.")
        if photo.quarantine_key:  # An upload: only the fenced processing job may publish it.
            raise ValidationError("Uploaded photos become ready only through verified processing.")
        try:
            storage.verify(_reference(photo))
        except StorageError:
            photo.status = PhotoEvidence.Status.FAILED
            photo.failure_code = "storage_verification_failed"
            photo.failed_at = timezone.now()
            photo.save(update_fields=["status", "failure_code", "failed_at"])
            unavailable = True
        else:
            photo.status = PhotoEvidence.Status.READY
            photo.ready_at = timezone.now()
            photo.save(update_fields=["status", "ready_at"])
    if unavailable:
        raise PhotoUnavailable()
    return photo


def read_ready_photo(ctx: TenantContext, case_id, photo_id, storage: ObjectStorage) -> tuple[bytes, str]:
    """Recheck live membership, case scope and stored bytes on every content read."""
    current = _current_context(ctx)
    photo = _photo(current, case_id, photo_id)
    if photo.status != PhotoEvidence.Status.READY:
        raise NotFound()
    try:
        content = storage.read(_reference(photo))
    except StorageError as exc:
        raise PhotoUnavailable() from exc
    return content, photo.media_type


# --- status and list (T08) ---------------------------------------------------------------------------


def _photo_states(photos) -> tuple[dict, dict]:
    """One query each for the page's processing jobs and accepted evidence rows."""
    keys = {processing_dedupe_key(p.pk): p.pk for p in photos}
    jobs = {
        keys[job.dedupe_key]: job
        for job in Job.objects.filter(dedupe_key__in=keys).only("dedupe_key", "status", "last_error_code")
    }
    evidence = {
        row["photo_id"]: row["id"]
        for row in Evidence.objects.filter(photo_id__in=[p.pk for p in photos]).values("photo_id", "id")
    }
    return jobs, evidence


def photo_state(photo: PhotoEvidence, job, evidence_id) -> tuple[str, str]:
    """What the UI shows. A pending photo whose job stopped is never reported as progressing."""
    if evidence_id is not None:
        return "attached", ""
    if photo.status == PhotoEvidence.Status.READY:
        return "ready", ""
    if photo.status == PhotoEvidence.Status.FAILED:
        return "failed", ""
    if job is None:
        return "needs_attention", "processing_job_missing"
    if job.status in (Job.Status.QUEUED, Job.Status.LEASED):
        return "processing", ""
    # Dead, cancelled, or finished without publishing: processing has stopped.
    return "needs_attention", job.last_error_code or f"processing_{job.status}"


def _iso(value):
    return value.isoformat() if value else None


def photo_payload(photo: PhotoEvidence, job, evidence_id, *, can_attach_case: bool) -> dict:
    state, attention_code = photo_state(photo, job, evidence_id)
    ready = photo.status == PhotoEvidence.Status.READY
    return {
        "photo_id": str(photo.pk),
        "status": photo.status,
        "state": state,
        "attention_code": attention_code,
        "failure_code": photo.failure_code,
        "media_type": photo.media_type,
        "original_sha256": photo.original_sha256,
        "derivative_sha256": photo.object_sha256 if ready else None,
        "derivative_size": photo.object_size if ready else None,
        "created_by": photo.created_by.email,
        "created_at": _iso(photo.created_at),
        "ready_at": _iso(photo.ready_at),
        "evidence_id": str(evidence_id) if evidence_id else None,
        "can_attach": can_attach_case and state == "ready",
    }


def _can_attach_case(current: TenantContext, case) -> bool:
    return current.has_role(Role.OPERATOR) and case.status != Case.Status.RESOLVED


def photo_status(ctx: TenantContext, case_id, photo_id) -> dict:
    current = _current_context(ctx)
    case = get_case(current, case_id)
    photo = get_scoped_or_404(
        PhotoEvidence.objects.filter(case=case).select_related("created_by"), current, photo_id
    )
    jobs, evidence = _photo_states([photo])
    return photo_payload(
        photo, jobs.get(photo.pk), evidence.get(photo.pk), can_attach_case=_can_attach_case(current, case)
    )


def list_photos(ctx: TenantContext, case_id, request) -> dict:
    """Bounded, cursor-paginated, newest first; any active member with access to the case."""
    current = _current_context(ctx)
    case = get_case(current, case_id)
    can_attach = _can_attach_case(current, case)
    queryset = PhotoEvidence.objects.filter(case=case, tenant=current.tenant).select_related("created_by")
    page = paginate(request, queryset, current, scope=f"case-photos:{case.pk}", serialize=lambda p: p)
    jobs, evidence = _photo_states(page["results"])
    page["results"] = [
        photo_payload(p, jobs.get(p.pk), evidence.get(p.pk), can_attach_case=can_attach)
        for p in page["results"]
    ]
    return page
