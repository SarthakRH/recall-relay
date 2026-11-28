"""T08 photo processing on T06 jobs: quarantine to verified sanitized derivative, and every failure
boundary. Synthetic images only; local private storage in a temporary directory; real child
processes for decoding (no network, no S3)."""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from PIL import Image, PngImagePlugin
from rest_framework.exceptions import NotFound, ValidationError

from cases import photo_processing, photo_upload, photo_views
from cases.models import PhotoDerivativeObject, PhotoEvidence
from cases.photo_evidence import mark_photo_ready, read_ready_photo
from cases.photo_upload import upload_pending_photo
from common import image_sandbox
from common.storage import LocalStorage, StorageError
from jobs import queue, runner
from jobs.models import Job, JobEvent
from tests.conftest import signed_in
from tests.t05 import exact_case

pytestmark = pytest.mark.django_db(transaction=True)
MARKER = b"synthetic-secret-location"


@pytest.fixture
def world(tenant_a, tmp_path, monkeypatch):
    case_world = exact_case(tenant_a)
    quarantine = LocalStorage(tmp_path / "quarantine")
    evidence = LocalStorage(tmp_path / "evidence")
    monkeypatch.setattr(photo_views, "get_quarantine_storage", lambda: quarantine)
    monkeypatch.setattr(photo_views, "get_photo_storage", lambda: evidence)
    return {**case_world, "quarantine": quarantine, "evidence": evidence}


def png_with_metadata(size=(4, 3)) -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", MARKER.decode())
    output = io.BytesIO()
    Image.new("RGB", size, "blue").save(output, format="PNG", pnginfo=info)
    return output.getvalue()


def jpeg_with_exif() -> bytes:
    exif = Image.Exif()
    exif[0x010E] = MARKER.decode()  # ImageDescription
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(output, format="JPEG", exif=exif.tobytes())
    return output.getvalue()


def upload(world, raw: bytes) -> PhotoEvidence:
    uploaded = SimpleUploadedFile("photo.bin", raw, content_type="application/octet-stream")
    return upload_pending_photo(world["operator"], world["case"].pk, uploaded, world["quarantine"])


def job_for(photo) -> Job:
    return Job.objects.get(dedupe_key=photo_processing.processing_dedupe_key(photo.pk))


def run(photo) -> str:
    lease = queue.claim("test-worker")
    assert lease is not None and str(lease.job_id) == str(job_for(photo).pk)
    return runner.run_lease(lease, heartbeat_seconds=5)


def files(storage: LocalStorage) -> list[bytes]:
    return [path.read_bytes() for path in sorted((storage.root / "objects").iterdir())]


def assert_never_ready(world, photo, status="pending"):
    photo.refresh_from_db()
    assert photo.status == status and photo.object_key == "" and photo.ready_at is None
    with pytest.raises(NotFound):  # Nothing is readable as evidence.
        read_ready_photo(world["operator"], world["case"].pk, photo.pk, world["evidence"])


def sandbox_with(monkeypatch, **limits):
    real = image_sandbox.prepare_in_sandbox
    monkeypatch.setattr(photo_processing, "prepare_in_sandbox", lambda raw: real(raw, **limits))


# --- Enqueue in the upload transaction ---------------------------------------------------------


def test_the_pending_photo_and_its_job_commit_together(world):
    photo = upload(world, png_with_metadata())

    job = job_for(photo)
    assert (job.kind, job.status, job.payload) == (
        "cases.process_photo",
        "queued",
        {"photo_id": str(photo.pk)},
    )
    assert (job.tenant_id, job.created_by_id) == (world["case"].tenant_id, world["operator"].user.pk)
    assert photo.status == "pending" and photo.object_key == ""


def test_a_failed_enqueue_leaves_no_photo_job_or_quarantine_object(world, monkeypatch):
    def broken(photo):
        raise RuntimeError("synthetic enqueue failure")

    monkeypatch.setattr(photo_upload, "enqueue_photo_processing", broken)
    with pytest.raises(RuntimeError, match="enqueue"):
        upload(world, png_with_metadata())

    assert not PhotoEvidence.objects.exists() and not Job.objects.exists()
    assert files(world["quarantine"]) == []


def test_the_upload_request_never_decodes(world, api_client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("decoding in the web request")

    monkeypatch.setattr(photo_processing, "prepare_in_sandbox", forbidden)
    monkeypatch.setattr("common.image_preparation.prepare_evidence_image", forbidden)
    signed_in(api_client, world["operator"].user, world["case"].tenant)
    url = reverse("case-photo-upload", kwargs={"case_id": world["case"].pk})
    response = api_client.post(
        url, {"photo": SimpleUploadedFile("a.png", png_with_metadata())}, format="multipart"
    )

    assert response.status_code == 201 and response.json()["status"] == "pending"


# --- Success -----------------------------------------------------------------------------------


@pytest.mark.parametrize("make", [png_with_metadata, jpeg_with_exif], ids=["png", "jpeg"])
def test_processing_publishes_a_verified_sanitized_derivative(world, make):
    raw = make()
    assert MARKER in raw
    photo = upload(world, raw)

    assert run(photo) == "succeeded"

    photo.refresh_from_db()
    assert photo.status == "ready" and photo.ready_at is not None and photo.failure_code == ""
    (derivative,) = files(world["evidence"])  # Written only to the separate evidence storage.
    assert derivative != raw and MARKER not in derivative  # Re-encoded; metadata removed.
    assert files(world["quarantine"]) == [raw]  # Raw stays quarantined for later cleanup.
    content, media_type = read_ready_photo(world["operator"], world["case"].pk, photo.pk, world["evidence"])
    assert content == derivative and media_type == photo.media_type
    record = PhotoDerivativeObject.objects.get(photo=photo)
    assert (record.object_key, record.object_sha256) == (photo.object_key, photo.object_sha256)
    assert job_for(photo).result["outcome"] == "ready"


def test_rerunning_a_finished_photo_job_changes_nothing(world):
    photo = upload(world, png_with_metadata())
    run(photo)
    photo.refresh_from_db()
    ready_key = photo.object_key

    result = photo_processing.process_photo_job(_FakeCtx({"photo_id": str(photo.pk)}))

    assert result == {"outcome": "not_pending", "status": "ready"}
    photo.refresh_from_db()
    assert photo.object_key == ready_key and PhotoDerivativeObject.objects.count() == 1


class _FakeCtx:
    def __init__(self, payload):
        self.payload = payload

    def commit(self):  # pragma: no cover - must not be reached for a finished photo.
        raise AssertionError("no publish expected")

    def check(self):
        pass


# --- The image is rejected: failed, never ready ------------------------------------------------


MALFORMED_PNG = (
    b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (16).to_bytes(4, "big") + (16).to_bytes(4, "big")
    + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00" + b"synthetic garbage after a valid-looking header"
)  # fmt: skip


def test_a_malformed_image_fails_and_is_never_ready(world):
    photo = upload(world, MALFORMED_PNG)  # Passes the shallow web-request framing check.

    assert run(photo) == "succeeded"  # The job finished; the photo did not.
    assert_never_ready(world, photo, status="failed")
    assert photo.failure_code == "invalid_image"
    assert files(world["evidence"]) == [] and not PhotoDerivativeObject.objects.exists()


def test_an_image_over_the_memory_limit_fails_closed(world, monkeypatch):
    output = io.BytesIO()
    Image.new("RGB", (4400, 4400), "red").save(output, format="PNG")  # 19.4 MP in a small file.
    photo = upload(world, output.getvalue())
    sandbox_with(monkeypatch, memory_bytes=120 * 1024 * 1024)

    run(photo)

    assert_never_ready(world, photo, status="failed")
    assert photo.failure_code == "memory_limit_exceeded"
    assert files(world["evidence"]) == []


def test_a_decode_over_the_time_limit_is_killed_and_fails(world, monkeypatch):
    photo = upload(world, png_with_metadata())
    sandbox_with(monkeypatch, timeout=0.001)  # Shorter than the child's start-up.

    run(photo)

    assert_never_ready(world, photo, status="failed")
    assert photo.failure_code == "decode_timeout"


@pytest.mark.parametrize("tamper", ["quarantine_bytes", "original_hash"])
def test_quarantine_bytes_must_match_the_original_upload(world, tamper):
    photo = upload(world, png_with_metadata())
    if tamper == "quarantine_bytes":
        (world["quarantine"].root / photo.quarantine_key).write_bytes(png_with_metadata((5, 5)))
        expected = "quarantine_verification_failed"
    else:
        PhotoEvidence.objects.filter(pk=photo.pk).update(original_sha256="0" * 64)
        expected = "original_hash_mismatch"

    run(photo)

    assert_never_ready(world, photo, status="failed")
    assert photo.failure_code == expected and files(world["evidence"]) == []


# --- Infrastructure failures: the photo stays pending, nothing is published --------------------


def test_an_unavailable_memory_limit_stops_without_decoding(world, monkeypatch):
    photo = upload(world, png_with_metadata())
    sandbox_with(monkeypatch, memory_bytes=0)  # The real child refuses: no limit, no decode.

    assert run(photo) == "dead"

    assert_never_ready(world, photo)
    assert job_for(photo).last_error_code == "resource_limit_unavailable"
    assert files(world["evidence"]) == []


@pytest.mark.parametrize("operation", ["write", "verify"])
def test_a_failed_storage_operation_retries_and_publishes_nothing(world, monkeypatch, operation):
    photo = upload(world, png_with_metadata())
    evidence = world["evidence"]

    def broken(*args, **kwargs):
        raise StorageError(f"synthetic {operation} failure")

    if operation == "write":
        monkeypatch.setattr(evidence, "write", broken)
    else:
        # LocalStorage.write verifies internally; fail only the job's own later verification.
        real_write = evidence.write

        def write_then_break_verify(data):
            reference = real_write(data)
            monkeypatch.setattr(evidence, "verify", broken)
            return reference

        monkeypatch.setattr(evidence, "write", write_then_break_verify)

    assert run(photo) == "retry"

    assert_never_ready(world, photo)
    assert job_for(photo).last_error_code == "StorageError"
    # A failed verify happens after the write: that object is recorded for cleanup.
    assert PhotoDerivativeObject.objects.filter(photo=photo).count() == (1 if operation == "verify" else 0)


def test_a_lost_lease_publishes_nothing_and_records_the_orphan(world, monkeypatch):
    photo = upload(world, png_with_metadata())
    lease = queue.claim("slow-worker")
    real_write = world["evidence"].write

    def write_then_lose_the_lease(data):
        reference = real_write(data)
        Job.objects.filter(pk=lease.job_id).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        assert queue.claim("new-worker") is not None  # Another worker takes the job over.
        return reference

    monkeypatch.setattr(world["evidence"], "write", write_then_lose_the_lease)

    assert runner.run_lease(lease, heartbeat_seconds=5) == "stale"

    assert_never_ready(world, photo)
    orphan = PhotoDerivativeObject.objects.get(photo=photo)
    assert (world["evidence"].root / orphan.object_key).exists()  # Recorded for later cleanup.
    assert JobEvent.objects.filter(job_id=lease.job_id, kind="stale_rejected").count() == 1


def test_a_failed_fenced_completion_rolls_back_ready_and_a_retry_publishes_once(world, monkeypatch):
    photo = upload(world, png_with_metadata())
    real_event = queue._event

    def fail_success_event(job, kind, **kwargs):
        if kind == JobEvent.Kind.SUCCEEDED:
            raise RuntimeError("synthetic completion failure")
        return real_event(job, kind, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(queue, "_event", fail_success_event)
        assert run(photo) == "retry"

    assert_never_ready(world, photo)  # The ready update rolled back with the failed completion.
    first = PhotoDerivativeObject.objects.get(photo=photo)
    assert job_for(photo).status == "queued"

    Job.objects.filter(pk=job_for(photo).pk).update(available_at=timezone.now())
    assert run(photo) == "succeeded"
    photo.refresh_from_db()
    assert photo.status == "ready"
    records = PhotoDerivativeObject.objects.filter(photo=photo).order_by("id")
    assert records.count() == 2 and photo.object_key == records.last().object_key
    assert first.object_key != photo.object_key  # The first attempt's object is a recorded orphan.


# --- No other route to "ready" -----------------------------------------------------------------


def test_an_uploaded_photo_cannot_be_marked_ready_outside_the_job(world):
    photo = upload(world, png_with_metadata())

    with pytest.raises(ValidationError, match="verified processing"):
        mark_photo_ready(world["operator"], world["case"].pk, photo.pk, world["evidence"])
    assert_never_ready(world, photo)


def test_the_database_refuses_ready_without_a_derivative(world):
    photo = upload(world, png_with_metadata())

    with pytest.raises(IntegrityError), transaction.atomic():
        PhotoEvidence.objects.filter(pk=photo.pk).update(status="ready", ready_at=timezone.now())
    assert_never_ready(world, photo)
