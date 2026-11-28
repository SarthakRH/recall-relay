"""Turn a quarantined pending photo into a verified, sanitized ready photo (T08, on T06 jobs).

`enqueue_photo_processing` runs in the upload's transaction, so the pending row and its job
commit together. `process_photo_job` then:

1. verifies the quarantined bytes against their recorded size and hash, and that hash against
   the original upload hash;
2. decodes and re-encodes them only in a separate, time- and memory-limited process
   (`common.image_sandbox`), never in the web request or the worker process;
3. writes the derivative to the separate private evidence storage, records it immediately in
   `PhotoDerivativeObject` (for later orphan cleanup), and verifies it;
4. publishes the derivative reference and `ready` only inside the lease-fenced `ctx.commit()`.

A malformed or over-limit image becomes `failed` (also only inside `ctx.commit()`). A storage error
retries the job and leaves the photo `pending`. An unavailable resource limit or worker stops the
job (dead) and leaves the photo `pending`: fail closed, never decode without the limit. A lost lease
or a failed completion publishes nothing; the recorded derivative is then an orphan.
"""

import sys
from importlib import metadata

from django.utils import timezone

from cases.models import PhotoDerivativeObject, PhotoEvidence
from common import image_sandbox
from common.image_sandbox import SandboxRejected, prepare_in_sandbox
from common.storage import MissingObject, ObjectMismatch, StoredObject, UnsafeObjectKey
from jobs.queue import PermanentJobError, enqueue
from jobs.registry import register

PROCESS_PHOTO = "cases.process_photo"
# The image itself is unacceptable: the photo fails. Anything else is not the image's fault.
_REJECTING_CODES = {
    "invalid_image",
    "memory_limit_exceeded",
    "decode_timeout",
    "input_too_large",
    "invalid_output",
    "decode_crashed",
}


# Bump when `prepare_evidence_image` changes what it does to the pixels or metadata.
PREPARATION_VERSION = 1


def transformation_record(photo: PhotoEvidence, reference: StoredObject, lease) -> dict:
    """How this derivative was made from the original. Image preparation is not a safety finding."""
    jpeg = photo.media_type == PhotoEvidence.MediaType.JPEG
    return {
        "pipeline": "common.image_preparation.prepare_evidence_image",
        "pipeline_version": PREPARATION_VERSION,
        "steps": [
            "verify_quarantine_against_original_sha256",
            "full_decode",
            "apply_exif_orientation",
            "copy_pixels_to_new_canvas",
            "reencode",
        ],
        "metadata_removed": ["exif", "icc_profile", "png_text", "other_source_metadata"],
        "input_media_type": photo.media_type,
        "output_media_type": photo.media_type,
        "encoder": (
            {"format": "JPEG", "quality": 85, "optimize": True}
            if jpeg
            else {"format": "PNG", "optimize": True}
        ),
        "library": {"pillow": metadata.version("pillow")},
        "sandbox": {
            "platform": sys.platform,
            "memory_bytes": image_sandbox.DECODE_MEMORY_BYTES,
            "timeout_seconds": image_sandbox.DECODE_TIMEOUT_SECONDS,
        },
        "original_sha256": photo.original_sha256,
        "derivative_sha256": reference.sha256,
        "derivative_size": reference.size,
        "job_id": str(lease.job_id),
        "attempt": lease.attempt,
        "is_safety_assessment": False,
    }


def processing_dedupe_key(photo_id) -> str:
    return f"photo-process:{photo_id}"


def enqueue_photo_processing(photo: PhotoEvidence):
    """Call inside the transaction that creates the pending photo."""
    job, _ = enqueue(
        PROCESS_PHOTO,
        {"photo_id": str(photo.pk)},
        tenant=photo.tenant,
        actor=photo.created_by,
        dedupe_key=processing_dedupe_key(photo.pk),
    )
    return job


def _quarantine_reference(photo: PhotoEvidence) -> StoredObject:
    return StoredObject(
        key=photo.quarantine_key,
        size=photo.quarantine_size,
        sha256=photo.quarantine_sha256,
        version_id=photo.quarantine_version_id or None,
    )


def _locked_pending(photo_id, expected: PhotoEvidence) -> PhotoEvidence | None:
    """Re-read under a row lock inside the fence; None if it changed since processing began."""
    locked = PhotoEvidence.objects.select_for_update().get(pk=photo_id)
    if locked.status != PhotoEvidence.Status.PENDING or (
        locked.quarantine_key,
        locked.quarantine_sha256,
        locked.original_sha256,
    ) != (expected.quarantine_key, expected.quarantine_sha256, expected.original_sha256):
        return None
    return locked


def _reject(ctx, photo: PhotoEvidence, code: str) -> dict:
    with ctx.commit() as tx:
        locked = _locked_pending(photo.pk, photo)
        if locked is None:
            tx.result = {"outcome": "superseded"}
        else:
            locked.status = PhotoEvidence.Status.FAILED
            locked.failure_code = code[:40]
            locked.failed_at = timezone.now()
            locked.save(update_fields=["status", "failure_code", "failed_at"])
            tx.result = {"outcome": "rejected", "code": code}
    return tx.result


@register(PROCESS_PHOTO)
def process_photo_job(ctx):
    from cases import photo_views  # The storage factories; imported late to avoid an import cycle.

    photo = PhotoEvidence.objects.filter(pk=ctx.payload.get("photo_id")).first()
    if photo is None:
        raise PermanentJobError("photo_missing")
    if photo.status != PhotoEvidence.Status.PENDING:
        return {"outcome": "not_pending", "status": photo.status}  # Re-run after completion: no-op.
    if not photo.quarantine_key:
        raise PermanentJobError("no_quarantine_object")

    # 1. The quarantined bytes must be exactly the bytes that were uploaded.
    if photo.quarantine_sha256 != photo.original_sha256:
        return _reject(ctx, photo, "original_hash_mismatch")
    try:
        raw = photo_views.get_quarantine_storage().read(_quarantine_reference(photo))
    except (MissingObject, ObjectMismatch, UnsafeObjectKey):
        return _reject(ctx, photo, "quarantine_verification_failed")
    # Any other StorageError propagates: the job retries and the photo stays pending.
    ctx.check()

    # 2. Decode and re-encode only in the limited child process.
    try:
        derivative = prepare_in_sandbox(raw)
    except SandboxRejected as exc:
        if exc.code in _REJECTING_CODES:
            return _reject(ctx, photo, exc.code)
        raise PermanentJobError(exc.code) from exc  # Fail closed: the photo stays pending.
    ctx.check()

    # 3. Separate private storage; record the object before anything can publish it.
    evidence = photo_views.get_photo_storage()
    reference = evidence.write(derivative)
    PhotoDerivativeObject.objects.create(
        photo=photo,
        job_id=ctx.lease.job_id,
        attempt=ctx.lease.attempt,
        object_key=reference.key,
        object_size=reference.size,
        object_sha256=reference.sha256,
        object_version_id=reference.version_id or "",
    )
    evidence.verify(reference)  # A StorageError here retries; nothing has been published.
    ctx.check()

    # 4. Publish only through the lease fence.
    with ctx.commit() as tx:
        locked = _locked_pending(photo.pk, photo)
        if locked is None:
            tx.result = {"outcome": "superseded"}
        else:
            locked.object_key = reference.key
            locked.object_size = reference.size
            locked.object_sha256 = reference.sha256
            locked.object_version_id = reference.version_id or ""
            locked.status = PhotoEvidence.Status.READY
            locked.ready_at = timezone.now()
            locked.failure_code = ""
            locked.transformation = transformation_record(locked, reference, ctx.lease)
            locked.save(
                update_fields=[
                    "transformation",
                    "object_key",
                    "object_size",
                    "object_sha256",
                    "object_version_id",
                    "status",
                    "ready_at",
                    "failure_code",
                ]
            )
            tx.result = {"outcome": "ready", "object_sha256": reference.sha256, "object_size": reference.size}
    return tx.result
