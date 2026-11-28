"""Synthetic photo state and download security against disposable PostgreSQL."""

import hashlib
import io

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.exceptions import NotFound, PermissionDenied

from cases import photo_views
from cases.models import Evidence, PhotoEvidence
from cases.photo_evidence import (
    PhotoUnavailable,
    create_pending_photo,
    mark_photo_ready,
    read_ready_photo,
)
from common.image_preparation import prepare_evidence_image
from common.storage import LocalStorage
from tests.conftest import signed_in
from tests.t05 import exact_case

pytestmark = pytest.mark.django_db


@pytest.fixture
def photo_world(tenant_a, tmp_path, monkeypatch):
    world = exact_case(tenant_a)
    output = io.BytesIO()
    Image.new("RGB", (3, 2), "#2468ac").save(output, format="PNG")
    sanitized = prepare_evidence_image(output.getvalue())
    adapter = LocalStorage(tmp_path / "private")
    reference = adapter.write(sanitized)
    photo = create_pending_photo(
        world["operator"],
        world["case"].pk,
        reference=reference,
        original_sha256=hashlib.sha256(output.getvalue()).hexdigest(),
        media_type="image/png",
    )
    monkeypatch.setattr(photo_views, "get_photo_storage", lambda: adapter)
    return world, photo, adapter, sanitized


def content_url(world, photo):
    return reverse("case-photo-content", kwargs={"case_id": world["case"].pk, "photo_id": photo.pk})


def test_pending_photo_is_scoped_and_not_accepted_or_readable(photo_world, api_client):
    world, photo, adapter, _ = photo_world
    assert photo.status == PhotoEvidence.Status.PENDING
    assert photo.tenant_id == world["case"].tenant_id
    assert photo.case_id == world["case"].pk
    assert photo.created_by_id == world["operator"].user.pk
    assert photo.object_key.startswith("objects/")
    assert len(photo.original_sha256) == len(photo.object_sha256) == 64
    assert not Evidence.objects.filter(case=world["case"]).exists()

    signed_in(api_client, world["operator"].user, world["case"].tenant)
    assert api_client.get(content_url(world, photo)).status_code == 404
    assert (
        api_client.get(reverse("case-detail", kwargs={"case_id": world["case"].pk})).json()["evidence"] == []
    )
    with pytest.raises(NotFound):
        read_ready_photo(world["operator"], world["case"].pk, photo.pk, adapter)


def test_verified_ready_photo_download_has_only_private_content(photo_world, api_client):
    world, photo, adapter, sanitized = photo_world
    marked = mark_photo_ready(world["operator"], world["case"].pk, photo.pk, adapter)
    assert marked.status == PhotoEvidence.Status.READY and marked.ready_at is not None

    signed_in(api_client, world["operator"].user, world["case"].tenant)
    response = api_client.get(content_url(world, photo))
    assert response.status_code == 200 and response.content == sanitized
    assert response["Content-Type"] == "image/png"
    assert response["Content-Disposition"] == 'attachment; filename="evidence-photo.png"'
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert b"objects/" not in response.content


def test_cross_tenant_and_missing_case_or_photo_return_404(photo_world, api_client, owner_b):
    world, photo, adapter, _ = photo_world
    mark_photo_ready(world["operator"], world["case"].pk, photo.pk, adapter)
    other_user, other_membership = owner_b
    signed_in(api_client, other_user, other_membership.tenant)
    assert api_client.get(content_url(world, photo)).status_code == 404
    assert (
        api_client.get(
            reverse("case-photo-content", kwargs={"case_id": world["case"].pk, "photo_id": "missing"})
        ).status_code
        == 404
    )
    with pytest.raises(NotFound):
        read_ready_photo(world["operator"], world["case"].pk, "00000000-0000-0000-0000-000000000000", adapter)


def test_revoked_membership_cannot_read_ready_photo(photo_world, api_client):
    world, photo, adapter, _ = photo_world
    mark_photo_ready(world["operator"], world["case"].pk, photo.pk, adapter)
    signed_in(api_client, world["operator"].user, world["case"].tenant)
    world["operator"].membership.revoked_at = timezone.now()
    world["operator"].membership.save(update_fields=["revoked_at"])

    assert api_client.get(content_url(world, photo)).status_code == 403
    with pytest.raises(PermissionDenied):
        read_ready_photo(world["operator"], world["case"].pk, photo.pk, adapter)


@pytest.mark.parametrize("change", ["missing", "mismatch"])
def test_ready_photo_missing_or_mismatched_object_fails_closed(photo_world, api_client, change):
    world, photo, adapter, _ = photo_world
    mark_photo_ready(world["operator"], world["case"].pk, photo.pk, adapter)
    path = adapter.root / photo.object_key
    if change == "missing":
        path.unlink()
    else:
        path.write_bytes(b"tampered synthetic bytes")

    signed_in(api_client, world["operator"].user, world["case"].tenant)
    response = api_client.get(content_url(world, photo))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "PHOTO_UNAVAILABLE"
    assert photo.object_key not in str(response.json())


def test_failed_verification_marks_photo_failed_and_never_readable(photo_world):
    world, photo, adapter, _ = photo_world
    (adapter.root / photo.object_key).unlink()
    with pytest.raises(PhotoUnavailable):
        mark_photo_ready(world["operator"], world["case"].pk, photo.pk, adapter)
    photo.refresh_from_db()
    assert photo.status == PhotoEvidence.Status.FAILED
    assert photo.failure_code == "storage_verification_failed"
    assert photo.ready_at is None
    assert not Evidence.objects.filter(case=world["case"]).exists()
    with pytest.raises(NotFound):
        read_ready_photo(world["operator"], world["case"].pk, photo.pk, adapter)


@pytest.mark.django_db(transaction=True)
def test_database_rejects_photo_case_from_another_tenant(tenant_a, tenant_b, tmp_path):
    world = exact_case(tenant_a)
    adapter = LocalStorage(tmp_path / "private")
    reference = adapter.write(b"synthetic object")
    with pytest.raises(IntegrityError), transaction.atomic():
        PhotoEvidence.objects.create(
            tenant=tenant_b,
            case=world["case"],
            created_by=world["operator"].user,
            original_sha256="a" * 64,
            object_key=reference.key,
            object_size=reference.size,
            object_sha256=reference.sha256,
            media_type="image/png",
        )
