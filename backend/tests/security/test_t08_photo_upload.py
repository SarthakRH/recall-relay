"""Synthetic upload checks against an isolated disposable PostgreSQL database."""

import hashlib
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image
from rest_framework.exceptions import ValidationError

from cases import photo_views
from cases.models import Evidence, PhotoEvidence
from cases.photo_upload import PhotoTooLarge, upload_pending_photo
from common.storage import MAX_OBJECT_BYTES, LocalStorage, StorageError
from tests.conftest import csrf_token, make_member, signed_in
from tests.t05 import exact_case

pytestmark = pytest.mark.django_db


@pytest.fixture
def upload_world(tenant_a, tmp_path, monkeypatch):
    world = exact_case(tenant_a)
    quarantine = LocalStorage(tmp_path / "quarantine")
    monkeypatch.setattr(photo_views, "get_quarantine_storage", lambda: quarantine)
    output = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return world, quarantine, output.getvalue()


def upload_url(world):
    return reverse("case-photo-upload", kwargs={"case_id": world["case"].pk})


def file(data, name="misleading.jpg", mime="text/plain"):
    return SimpleUploadedFile(name, data, content_type=mime)


def test_pending_upload_needs_csrf_and_stores_raw_only(upload_world, csrf_client):
    world, quarantine, raw = upload_world
    signed_in(csrf_client, world["operator"].user, world["case"].tenant)
    assert csrf_client.post(upload_url(world), {"photo": file(raw)}, format="multipart").status_code == 403
    token = csrf_token(csrf_client)
    response = csrf_client.post(
        upload_url(world), {"photo": file(raw)}, format="multipart", HTTP_X_CSRFTOKEN=token
    )
    assert response.status_code == 201
    assert set(response.json()) == {"photo_id", "status"}
    assert response.json()["status"] == "pending"
    photo = PhotoEvidence.objects.get(pk=response.json()["photo_id"])
    assert photo.tenant_id == world["case"].tenant_id
    assert photo.case_id == world["case"].pk
    assert photo.created_by_id == world["operator"].user.pk
    assert photo.original_sha256 == hashlib.sha256(raw).hexdigest()
    assert photo.quarantine_sha256 == photo.original_sha256
    assert photo.quarantine_size == len(raw)
    assert (quarantine.root / photo.quarantine_key).read_bytes() == raw
    assert photo.object_key == photo.object_sha256 == ""
    assert photo.object_size == 0 and photo.ready_at is None
    assert photo.media_type == "image/png"  # Derived from bytes, never the claimed MIME/name.
    assert not Evidence.objects.filter(case=world["case"]).exists()
    content = reverse("case-photo-content", kwargs={"case_id": world["case"].pk, "photo_id": photo.pk})
    assert csrf_client.get(content).status_code == 404


@pytest.mark.parametrize("raw,expected", [(b"not an image", 400), (b"\x89PNG\r\n\x1a\n", 400)])
def test_malformed_upload_is_rejected_before_storage(upload_world, api_client, raw, expected):
    world, quarantine, _ = upload_world
    signed_in(api_client, world["operator"].user, world["case"].tenant)
    assert (
        api_client.post(upload_url(world), {"photo": file(raw)}, format="multipart").status_code == expected
    )
    assert not PhotoEvidence.objects.exists()
    assert not list((quarantine.root / "objects").iterdir())


def test_oversized_upload_is_rejected(upload_world, api_client):
    world, quarantine, raw = upload_world
    signed_in(api_client, world["operator"].user, world["case"].tenant)
    oversized = raw + b"x" * (MAX_OBJECT_BYTES + 1 - len(raw))
    response = api_client.post(upload_url(world), {"photo": file(oversized)}, format="multipart")
    assert response.status_code == 413
    assert not PhotoEvidence.objects.exists()
    assert not list((quarantine.root / "objects").iterdir())


def test_chunk_limit_overrides_untrusted_size(upload_world, monkeypatch):
    world, quarantine, raw = upload_world

    class FalseSizeUpload:
        size = 1

        def chunks(self, chunk_size):
            yield raw
            for _ in range(MAX_OBJECT_BYTES // chunk_size + 1):
                yield b"x" * chunk_size

    writes = []
    monkeypatch.setattr(quarantine, "write", lambda data: writes.append(data))
    with pytest.raises(PhotoTooLarge, match="5 MiB"):
        upload_pending_photo(world["operator"], world["case"].pk, FalseSizeUpload(), quarantine)
    assert writes == [] and not PhotoEvidence.objects.exists()


def test_cross_tenant_case_denied_before_quarantine_write(upload_world, api_client, tenant_b, monkeypatch):
    world, quarantine, raw = upload_world
    other_user, _ = make_member(tenant_b, "operator@b.test", operator=True)
    signed_in(api_client, other_user, tenant_b)
    writes = []
    monkeypatch.setattr(quarantine, "write", lambda data: writes.append(data))
    assert api_client.post(upload_url(world), {"photo": file(raw)}, format="multipart").status_code == 404
    assert writes == [] and not PhotoEvidence.objects.exists()


def test_quarantine_write_failure_leaves_no_row(upload_world, api_client, monkeypatch):
    world, quarantine, raw = upload_world
    signed_in(api_client, world["operator"].user, world["case"].tenant)

    def fail(_data):
        raise StorageError("synthetic write failure")

    monkeypatch.setattr(quarantine, "write", fail)
    response = api_client.post(upload_url(world), {"photo": file(raw)}, format="multipart")
    assert response.status_code == 503
    assert not PhotoEvidence.objects.exists()
    assert not Evidence.objects.exists()


def test_chunk_read_failure_never_writes(upload_world, monkeypatch):
    world, quarantine, raw = upload_world

    class BrokenUpload:
        size = len(raw)

        def chunks(self, chunk_size):
            yield raw[:chunk_size]
            raise OSError("synthetic interrupted upload")

    writes = []
    monkeypatch.setattr(quarantine, "write", lambda data: writes.append(data))
    with pytest.raises(ValidationError, match="Upload could not be read"):
        upload_pending_photo(world["operator"], world["case"].pk, BrokenUpload(), quarantine)
    assert writes == [] and not PhotoEvidence.objects.exists()
