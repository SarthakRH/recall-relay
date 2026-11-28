"""Per-tenant photo upload limits, checked under a tenant row lock (T08).

Limits (override with Django settings of the same name):
- `PHOTO_UPLOADS_PER_MINUTE` = 10 — master guide §7.5 ("10/min/tenant").
- `PHOTO_TENANT_QUOTA_BYTES` = 4 GiB — local default. The guide sets 20 GiB of active objects for
  the pilot (§2) and up to 5 tenants, but no per-tenant figure.
- `PHOTO_TENANT_MAX_PENDING` = 20 — local default that bounds unprocessed uploads per tenant.

Usage counts every stored byte the tenant still holds: quarantined originals not yet removed by
cleanup, every recorded derivative not yet removed (published or orphan), legacy ready objects,
plus a 5 MiB reservation per pending photo for the derivative it may still produce. A failed intake
rolls back with its row, so it releases its bytes; cleanup releases bytes when it marks an object
deleted. The caller holds the lock until its row commits, so concurrent uploads cannot both pass.
"""

from datetime import timedelta

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, Throttled

from accounts.models import Tenant
from cases.models import PhotoDerivativeObject, PhotoEvidence
from common.storage import MAX_OBJECT_BYTES

GiB = 1024**3


def limits() -> dict:
    return {
        "uploads_per_minute": getattr(settings, "PHOTO_UPLOADS_PER_MINUTE", 10),
        "quota_bytes": getattr(settings, "PHOTO_TENANT_QUOTA_BYTES", 4 * GiB),
        "max_pending": getattr(settings, "PHOTO_TENANT_MAX_PENDING", 20),
    }


class PhotoQuotaExceeded(APIException):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "This workspace has reached its photo storage quota."
    default_code = "photo_quota_exceeded"


class PhotoPendingLimit(APIException):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_detail = "Too many photos are still processing in this workspace. Try again later."
    default_code = "photo_pending_limit"


def _total(queryset, field) -> int:
    return queryset.aggregate(total=Sum(field))["total"] or 0


def tenant_usage_bytes(tenant_id) -> int:
    photos = PhotoEvidence.objects.filter(tenant_id=tenant_id)
    quarantine = _total(photos.filter(quarantine_deleted_at__isnull=True), "quarantine_size")
    derivatives = _total(
        PhotoDerivativeObject.objects.filter(photo__tenant_id=tenant_id, deleted_at__isnull=True),
        "object_size",
    )
    legacy = _total(photos.filter(quarantine_key="", status=PhotoEvidence.Status.READY), "object_size")
    reserved = photos.filter(status=PhotoEvidence.Status.PENDING).count() * MAX_OBJECT_BYTES
    return quarantine + derivatives + legacy + reserved


def lock_and_check(tenant_id, incoming_bytes: int) -> None:
    """Call inside the transaction that will create the pending photo; holds the lock to commit."""
    Tenant.objects.select_for_update().only("id").get(pk=tenant_id)
    limit = limits()
    recent = PhotoEvidence.objects.filter(
        tenant_id=tenant_id, created_at__gte=timezone.now() - timedelta(minutes=1)
    ).count()
    if recent >= limit["uploads_per_minute"]:
        raise Throttled(wait=60, detail="Photo upload rate limit reached for this workspace.")
    pending = PhotoEvidence.objects.filter(tenant_id=tenant_id, status=PhotoEvidence.Status.PENDING).count()
    if pending >= limit["max_pending"]:
        raise PhotoPendingLimit()
    # The new photo will hold its original plus a reserved derivative.
    if tenant_usage_bytes(tenant_id) + incoming_bytes + MAX_OBJECT_BYTES > limit["quota_bytes"]:
        raise PhotoQuotaExceeded()
