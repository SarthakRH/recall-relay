"""Accept a ready, processed photo as immutable case evidence through an explicit operator action (T08).

One transaction, lock order case then photo (as in `cases.workflow`): live operator membership, case
scope, open case and expected version; the photo must be ready, processed from an upload, carry a
transformation record matching its hashes, name a recorded derivative, and pass a fresh storage
verification. Then the evidence row, the case version bump, the audit event and the invalidation of
pending proposals commit together. Pending, failed, missing or tampered photos never become evidence.

A photo shows what the operator captured. It does not establish whether a product is safe.
"""

from django.db import transaction
from rest_framework.exceptions import PermissionDenied

from accounts.models import Role
from audit.services import record
from cases.models import Evidence, PhotoDerivativeObject, PhotoEvidence
from cases.photo_evidence import PhotoUnavailable, _current_context, _reference
from cases.workflow import (
    WorkflowConflict,
    WorkflowInvalid,
    _bump,
    _check_version,
    _invalidate_pending,
    _lock_case,
    _not_future,
    _recheck_actor,
    _require_open_case,
    _text,
)
from common.identifiers import canonical_sha256
from common.scoping import TenantContext, get_scoped_or_404
from common.storage import MissingObject, ObjectMismatch, ObjectStorage, StorageError, UnsafeObjectKey

MAX_CAPTION = 1000


class PhotoNotAttachable(WorkflowInvalid):
    default_code = "photo_not_attachable"


def _provenance(photo: PhotoEvidence) -> dict:
    """The immutable snapshot copied into the evidence row; storage keys stay server-side."""
    return {
        "photo_id": str(photo.pk),
        "media_type": photo.media_type,
        "original_sha256": photo.original_sha256,
        "derivative_sha256": photo.object_sha256,
        "derivative_size": photo.object_size,
        "derivative_version_id": photo.object_version_id,
        "ready_at": photo.ready_at.isoformat(),
        "uploaded_by": str(photo.created_by_id),
        "transformation": photo.transformation,
    }


def _require_attachable(photo: PhotoEvidence) -> None:
    if photo.status != PhotoEvidence.Status.READY:
        raise PhotoNotAttachable("Only a ready photo can be attached.", code="photo_not_ready")
    if Evidence.objects.filter(photo=photo).exists():
        raise WorkflowConflict("This photo is already attached as evidence.", code="photo_already_attached")
    transformation = photo.transformation or {}
    if (
        not photo.quarantine_key
        or transformation.get("original_sha256") != photo.original_sha256
        or transformation.get("derivative_sha256") != photo.object_sha256
        or transformation.get("derivative_size") != photo.object_size
    ):
        raise PhotoNotAttachable(
            "The photo has no matching processing record.", code="photo_provenance_missing"
        )
    if not PhotoDerivativeObject.objects.filter(
        photo=photo,
        object_key=photo.object_key,
        object_sha256=photo.object_sha256,
        object_size=photo.object_size,
    ).exists():
        raise PhotoNotAttachable("The photo derivative was not recorded.", code="photo_provenance_missing")


def attach_photo_evidence(
    ctx: TenantContext,
    case_id,
    photo_id,
    *,
    caption,
    origin,
    expected_version,
    storage: ObjectStorage,
    origin_note="",
    captured_at=None,
    request_id="",
) -> Evidence:
    current = _current_context(ctx)
    if not current.has_role(Role.OPERATOR):
        raise PermissionDenied("Operator role required.", code="role_required")
    if origin not in Evidence.Origin.values:
        raise WorkflowInvalid("Choose where this evidence came from.")
    note = (origin_note or "").strip()[:500]
    if origin == Evidence.Origin.OTHER and not note:
        raise WorkflowInvalid("Explain the evidence origin when choosing Other.")
    caption = _text(caption, "Photo caption", MAX_CAPTION)
    captured_at = _not_future(captured_at, "Captured time")

    with transaction.atomic():
        case = _lock_case(current, case_id)
        _recheck_actor(current, Role.OPERATOR)
        _require_open_case(case)
        _check_version(case, expected_version)
        photo = get_scoped_or_404(
            PhotoEvidence.objects.select_for_update().filter(case=case), current, photo_id
        )
        _require_attachable(photo)
        try:
            storage.verify(_reference(photo))  # The sanitized bytes, exactly as processed.
        except (MissingObject, ObjectMismatch, UnsafeObjectKey) as exc:
            raise PhotoNotAttachable(
                "The stored photo failed verification and cannot be evidence.",
                code="photo_verification_failed",
            ) from exc
        except StorageError as exc:
            raise PhotoUnavailable() from exc

        provenance = _provenance(photo)
        evidence = Evidence.objects.create(
            tenant_id=current.tenant.id,
            case=case,
            kind="photo",
            text=caption,
            content_sha256=canonical_sha256({"kind": "photo", "caption": caption, "photo": provenance}),
            origin=origin,
            origin_note=note,
            captured_at=captured_at or photo.created_at,
            task=None,
            source_actor=current.user,
            photo=photo,
            photo_provenance=provenance,
        )
        _bump(case)
        record(
            current,
            "evidence.photo_attached",
            evidence,
            case=case,
            metadata={
                "origin": origin,
                "photo_id": str(photo.pk),
                "original_sha256": photo.original_sha256,
                "derivative_sha256": photo.object_sha256,
                "pipeline_version": photo.transformation.get("pipeline_version"),
            },
            request_id=request_id,
        )
        _invalidate_pending(current, case, "Evidence changed after the proposal was drafted.", request_id)
    return evidence
