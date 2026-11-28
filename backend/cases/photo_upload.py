"""Bounded, authorized intake into private raw-photo quarantine."""

import hashlib
from typing import Protocol

from django.core.files.uploadhandler import FileUploadHandler
from django.db import transaction
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from accounts.models import Role
from cases.models import PhotoEvidence
from cases.photo_evidence import PhotoUnavailable, _current_context
from cases.photo_processing import enqueue_photo_processing
from cases.photo_quota import lock_and_check
from cases.selectors import get_case
from common.scoping import TenantContext
from common.storage import MAX_OBJECT_BYTES, StorageError, StoredObject, validate_reference

CHUNK_BYTES = 64 * 1024


class PhotoTooLarge(APIException):
    status_code = 413
    default_detail = "Photo exceeds the 5 MiB limit."
    default_code = "photo_too_large"


class BoundedPhotoUploadHandler(FileUploadHandler):
    """Stop multipart parsing before more than 5 MiB reaches temp storage."""

    chunk_size = CHUNK_BYTES

    def __init__(self, request):
        super().__init__(request)
        self.total = 0

    def receive_data_chunk(self, raw_data, start):
        self.total += len(raw_data)
        if self.total > MAX_OBJECT_BYTES:
            raise PhotoTooLarge()
        return raw_data

    def file_complete(self, file_size):
        return None


class QuarantineStorage(Protocol):
    def write(self, data: bytes) -> StoredObject: ...

    def delete(self, reference: StoredObject) -> None: ...


def _sniff_media_type(data: bytes) -> str:
    # Shallow framing only. Full image decoding belongs to the bounded worker.
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33:
        if data[8:16] == b"\x00\x00\x00\rIHDR" and int.from_bytes(data[16:20], "big") > 0:
            if int.from_bytes(data[20:24], "big") > 0:
                return PhotoEvidence.MediaType.PNG
    if data.startswith(b"\xff\xd8\xff") and len(data) >= 6 and data.endswith(b"\xff\xd9"):
        return PhotoEvidence.MediaType.JPEG
    raise ValidationError("Upload must be a JPEG or PNG photo.")


def authorize_photo_upload(ctx: TenantContext, case_id):
    """Check live membership, operator permission and selected-tenant case scope."""
    current = _current_context(ctx)
    if not current.has_role(Role.OPERATOR):
        raise PermissionDenied("Operator role required.", code="role_required")
    case = get_case(current, case_id)
    return current, case


def upload_pending_photo(
    ctx: TenantContext, case_id, uploaded_file, quarantine: QuarantineStorage
) -> PhotoEvidence:
    """Authorize first; hold at most 5 MiB before one private quarantine write."""
    current, case = authorize_photo_upload(ctx, case_id)
    if uploaded_file is None or not hasattr(uploaded_file, "chunks"):
        raise ValidationError("A photo file is required.")
    if isinstance(uploaded_file.size, int) and uploaded_file.size > MAX_OBJECT_BYTES:
        raise PhotoTooLarge()

    raw = bytearray()
    digest = hashlib.sha256()
    try:
        for chunk in uploaded_file.chunks(chunk_size=CHUNK_BYTES):
            if not isinstance(chunk, bytes):
                raise ValidationError("Invalid upload bytes.")
            if len(raw) + len(chunk) > MAX_OBJECT_BYTES:
                raise PhotoTooLarge()
            raw.extend(chunk)
            digest.update(chunk)
    except OSError as exc:
        raise ValidationError("Upload could not be read.") from exc
    media_type = _sniff_media_type(raw)
    reference = None
    try:
        # Quota check, quarantine write, pending row and processing job all happen under one tenant
        # lock and commit together, or none do: concurrent uploads cannot both pass the quota.
        with transaction.atomic():
            lock_and_check(current.tenant.id, len(raw))
            try:
                reference = quarantine.write(bytes(raw))
                validate_reference(reference)
                if reference.size != len(raw) or reference.sha256 != digest.hexdigest():
                    raise StorageError("Quarantine write did not match the upload.")
            except StorageError as exc:
                raise PhotoUnavailable() from exc
            photo = PhotoEvidence.objects.create(
                tenant=current.tenant,
                case=case,
                created_by=current.user,
                original_sha256=digest.hexdigest(),
                quarantine_key=reference.key,
                quarantine_size=reference.size,
                quarantine_sha256=reference.sha256,
                quarantine_version_id=reference.version_id or "",
                media_type=media_type,
            )
            enqueue_photo_processing(photo)
        return photo
    except Exception:
        if reference is not None:
            quarantine.delete(reference)
        raise
