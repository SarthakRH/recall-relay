"""T08 photo lifecycle: atomic upload quotas, scoped processing retry, conservative cleanup.

Synthetic images and temporary local storage only; real T06 runner, real decode child processes,
real concurrent PostgreSQL transactions (threads). Cleanup never touches project storage."""

import io
import json
import threading
import time
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.exceptions import Throttled

from audit.models import AuditEvent
from cases import photo_cleanup, photo_processing, photo_quota, photo_views
from cases.models import PhotoDerivativeObject, PhotoEvidence
from cases.photo_attach import attach_photo_evidence
from common import image_sandbox
from common.storage import LocalStorage
from jobs.models import Job, JobEvent
from tests.conftest import make_member, signed_in
from tests.security.test_t08_photo_processing import job_for, run, upload
from tests.t05 import exact_case, refreshed

pytestmark = pytest.mark.django_db(transaction=True)
MiB = 1024 * 1024


@pytest.fixture
def world(tenant_a, tmp_path, monkeypatch):
    case_world = exact_case(tenant_a)
    quarantine = LocalStorage(tmp_path / "quarantine")
    evidence = LocalStorage(tmp_path / "evidence")
    monkeypatch.setattr(photo_views, "get_quarantine_storage", lambda: quarantine)
    monkeypatch.setattr(photo_views, "get_photo_storage", lambda: evidence)
    return {**case_world, "quarantine": quarantine, "evidence": evidence}


def noise_png(seed: int, side: int = 48) -> bytes:
    pixels = bytes((seed * 31 + i * 7) % 256 for i in range(side * side * 3))
    image = Image.frombytes("RGB", (side, side), pixels)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def code(response) -> str:
    return response.json()["error"]["code"]


def concurrently(count, target):
    """Start `count` threads together; each runs `target(i)` on its own DB connection."""
    barrier = threading.Barrier(count)
    results = [None] * count

    def runner(i):
        try:
            barrier.wait()
            results[i] = ("ok", target(i))
        except Exception as exc:  # noqa: BLE001 - recorded for assertions
            results[i] = ("error", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


def slow_writes(monkeypatch, storage, seconds=0.4):
    """Widen the race window: each quarantine write waits while holding whatever locks it holds."""
    original = storage.write

    def slow(data):
        time.sleep(seconds)
        return original(data)

    monkeypatch.setattr(storage, "write", slow)


def dead_photo(world, monkeypatch) -> PhotoEvidence:
    photo = upload(world, noise_png(1))

    def unavailable(data, **kwargs):
        raise image_sandbox.SandboxRejected("resource_limit_unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("cases.photo_processing.prepare_in_sandbox", unavailable)
        assert run(photo) == "dead"
    return photo


def ready_photo(world, seed=2) -> PhotoEvidence:
    photo = upload(world, noise_png(seed))
    assert run(photo) == "succeeded"
    photo.refresh_from_db()
    assert photo.status == "ready"
    return photo


# --- quotas -----------------------------------------------------------------------------------------


def test_concurrent_uploads_cannot_bypass_the_byte_quota(world, settings, monkeypatch):
    raw = [noise_png(10), noise_png(11)]
    settings.PHOTO_TENANT_QUOTA_BYTES = 2 * 5 * MiB + max(map(len, raw)) + 100  # Room for exactly one.
    slow_writes(monkeypatch, world["quarantine"])
    results = concurrently(2, lambda i: upload(world, raw[i]))
    outcomes = sorted(r[0] for r in results)
    assert outcomes == ["error", "ok"], results
    error = next(r[1] for r in results if r[0] == "error")
    assert isinstance(error, photo_quota.PhotoQuotaExceeded)
    assert PhotoEvidence.objects.count() == Job.objects.count() == 1
    assert len(list((world["quarantine"].root / "objects").iterdir())) == 1  # The loser left nothing.


def test_concurrent_uploads_cannot_bypass_the_pending_limit(world, settings, monkeypatch):
    settings.PHOTO_TENANT_MAX_PENDING = 1
    slow_writes(monkeypatch, world["quarantine"])
    results = concurrently(3, lambda i: upload(world, noise_png(20 + i)))
    assert sorted(r[0] for r in results) == ["error", "error", "ok"], results
    assert all(isinstance(r[1], photo_quota.PhotoPendingLimit) for r in results if r[0] == "error")
    assert PhotoEvidence.objects.filter(status="pending").count() == 1


def test_upload_rate_is_ten_per_minute_by_default_and_answers_429(world, api_client, settings):
    assert photo_quota.limits() == {"uploads_per_minute": 10, "quota_bytes": 4 * 1024**3, "max_pending": 20}
    settings.PHOTO_UPLOADS_PER_MINUTE = 2
    upload(world, noise_png(30))
    upload(world, noise_png(31))
    with pytest.raises(Throttled):
        upload(world, noise_png(32))
    signed_in(api_client, world["operator"].user, world["case"].tenant)
    from django.core.files.uploadedfile import SimpleUploadedFile

    response = api_client.post(
        reverse("case-photo-upload", kwargs={"case_id": world["case"].pk}),
        {"photo": SimpleUploadedFile("p.png", noise_png(33), content_type="image/png")},
        format="multipart",
    )
    assert response.status_code == 429 and response.headers.get("Retry-After") == "60"
    PhotoEvidence.objects.update(created_at=timezone.now() - timedelta(minutes=2))  # Window passes.
    upload(world, noise_png(34))


def test_failed_intake_and_cleanup_release_quota(world, settings, monkeypatch):
    tenant_id = world["case"].tenant_id
    raw = noise_png(40)
    settings.PHOTO_TENANT_QUOTA_BYTES = 2 * 5 * MiB + 2 * len(raw) + 100

    def broken_enqueue(photo):
        raise RuntimeError("synthetic enqueue failure")

    with monkeypatch.context() as patch:
        patch.setattr("cases.photo_upload.enqueue_photo_processing", broken_enqueue)
        with pytest.raises(RuntimeError):
            upload(world, raw)
    assert photo_quota.tenant_usage_bytes(tenant_id) == 0  # Failed intake released everything.
    assert list((world["quarantine"].root / "objects").iterdir()) == []

    photo = ready_photo(world, seed=40)
    usage_ready = photo_quota.tenant_usage_bytes(tenant_id)
    assert usage_ready == photo.quarantine_size + photo.object_size
    orphan = world["evidence"].write(noise_png(41))
    record = PhotoDerivativeObject.objects.create(
        photo=photo, job_id=job_for(photo).pk, attempt=1, object_key=orphan.key,
        object_size=orphan.size, object_sha256=orphan.sha256,
    )  # fmt: skip
    assert photo_quota.tenant_usage_bytes(tenant_id) == usage_ready + orphan.size
    PhotoDerivativeObject.objects.filter(pk=record.pk).update(created_at=timezone.now() - timedelta(hours=25))
    stores = {"quarantine": world["quarantine"], "evidence": world["evidence"]}
    photo_cleanup.execute(photo_cleanup.plan(**stores), **stores)
    assert photo_quota.tenant_usage_bytes(tenant_id) == usage_ready  # Cleanup released the orphan.


# --- retry ------------------------------------------------------------------------------------------


def retry_url(world, photo):
    return reverse("case-photo-retry", kwargs={"case_id": world["case"].pk, "photo_id": photo.pk})


def retry(client, world, photo, key="photo-retry-key-0001", reason="Worker limit restored"):
    return client.post(retry_url(world, photo), {"reason": reason}, format="json", HTTP_IDEMPOTENCY_KEY=key)


def test_operator_retry_requeues_once_audits_and_then_processes(world, api_client, monkeypatch):
    photo = dead_photo(world, monkeypatch)
    job = job_for(photo)
    attempts = job.attempts
    client = signed_in(api_client, world["operator"].user, world["case"].tenant)

    first = retry(client, world, photo)
    assert first.status_code == 202, first.json()
    assert first.json()["state"] == "processing"
    replay = retry(client, world, photo)
    assert replay.status_code == 202 and replay.json() == first.json()
    again = retry(client, world, photo, key="photo-retry-key-0002")
    assert again.status_code == 409 and code(again) == "PROCESSING_ACTIVE"

    job.refresh_from_db()
    assert job.status == "queued" and job.attempts == attempts and job.max_attempts == attempts + 1
    assert JobEvent.objects.filter(job=job, kind="operator_retry").count() == 1
    assert AuditEvent.objects.filter(action="photo.processing_retried", object_id=photo.pk).count() == 1
    assert AuditEvent.objects.filter(action="job.operator_retry", object_id=job.pk).count() == 1
    assert Job.objects.filter(dedupe_key=photo_processing.processing_dedupe_key(photo.pk)).count() == 1

    assert run(photo) == "succeeded"
    photo.refresh_from_db()
    assert photo.status == "ready"


def test_concurrent_retries_grant_one_attempt(world, monkeypatch):
    photo = dead_photo(world, monkeypatch)
    from cases.photo_retry import PhotoRetryRefused, retry_photo_processing

    results = concurrently(
        3, lambda i: retry_photo_processing(world["operator"], world["case"].pk, photo.pk, reason=f"r{i}")
    )
    assert sorted(r[0] for r in results) == ["error", "error", "ok"], results
    assert all(isinstance(r[1], PhotoRetryRefused) for r in results if r[0] == "error")
    assert JobEvent.objects.filter(job=job_for(photo), kind="operator_retry").count() == 1


def test_ready_attached_failed_and_running_photos_are_not_retried(world, api_client):
    client = signed_in(api_client, world["operator"].user, world["case"].tenant)
    ready = ready_photo(world, seed=50)
    attached = ready_photo(world, seed=51)
    attach_photo_evidence(
        world["operator"], world["case"].pk, attached.pk, caption="Synthetic", origin="stock_check",
        expected_version=refreshed(world["case"]).version, storage=world["evidence"],
    )  # fmt: skip
    failed = upload(world, b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x01" * 2 + b"x" * 20)
    assert run(failed) == "succeeded"
    for n, photo in enumerate((ready, attached, failed)):
        response = retry(client, world, photo, key=f"photo-not-pending-{n}")
        assert response.status_code == 409 and code(response) == "PHOTO_NOT_PENDING"
    queued = upload(world, noise_png(52))
    response = retry(client, world, queued, key="photo-still-queued-1")
    assert response.status_code == 409 and code(response) == "PROCESSING_ACTIVE"
    assert not JobEvent.objects.filter(kind="operator_retry").exists()


def test_retry_rechecks_role_membership_and_tenant(world, api_client, tenant_b, monkeypatch):
    photo = dead_photo(world, monkeypatch)
    signed_in(api_client, world["reviewer"].user, world["case"].tenant)
    assert retry(api_client, world, photo, key="photo-retry-reviewer").status_code == 403
    other, _ = make_member(tenant_b, "operator@b.test", operator=True)
    signed_in(api_client, other, tenant_b)
    assert retry(api_client, world, photo, key="photo-retry-tenant-b").status_code == 404
    client = signed_in(api_client, world["operator"].user, world["case"].tenant)
    world["operator"].membership.revoked_at = timezone.now()
    world["operator"].membership.save(update_fields=["revoked_at"])
    assert retry(client, world, photo, key="photo-retry-revoked1").status_code == 403
    assert job_for(photo).status == "dead"


def test_a_missing_job_is_reenqueued_under_the_same_dedupe_key(world):
    photo = upload(world, noise_png(60))
    Job.objects.filter(pk=job_for(photo).pk).delete()
    from cases.photo_retry import retry_photo_processing

    job = retry_photo_processing(world["operator"], world["case"].pk, photo.pk, reason="Job lost")
    assert job.dedupe_key == photo_processing.processing_dedupe_key(photo.pk) and job.status == "queued"
    assert run(photo) == "succeeded"


# --- cleanup ----------------------------------------------------------------------------------------


def files(storage) -> set[str]:
    return {f"objects/{p.name}" for p in (storage.root / "objects").iterdir()}


def test_cleanup_protects_live_objects_and_deletes_only_confirmed_eligible_ones(world, monkeypatch):
    stores = {"quarantine": world["quarantine"], "evidence": world["evidence"]}
    now = timezone.now()
    ready = ready_photo(world, seed=70)
    attached = ready_photo(world, seed=71)
    attach_photo_evidence(
        world["operator"], world["case"].pk, attached.pk, caption="Synthetic", origin="stock_check",
        expected_version=refreshed(world["case"]).version, storage=world["evidence"],
    )  # fmt: skip
    stopped = dead_photo(world, monkeypatch)

    def orphan(photo, age):
        ref = world["evidence"].write(noise_png(age.seconds % 200 + 80))
        record = PhotoDerivativeObject.objects.create(
            photo=photo, job_id=job_for(photo).pk, attempt=1, object_key=ref.key,
            object_size=ref.size, object_sha256=ref.sha256,
        )  # fmt: skip
        PhotoDerivativeObject.objects.filter(pk=record.pk).update(created_at=now - age)
        return ref.key

    old_orphan = orphan(ready, timedelta(hours=30))
    young_orphan = orphan(ready, timedelta(hours=2))
    stopped_orphan = orphan(stopped, timedelta(days=3))

    def failed_photo(seed, failed_age):
        photo = upload(world, b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes([seed]) * 8 + b"x" * 20)
        assert run(photo) == "succeeded"
        PhotoEvidence.objects.filter(pk=photo.pk).update(failed_at=now - failed_age)
        photo.refresh_from_db()
        assert photo.status == "failed"
        return photo

    old_failed = failed_photo(1, timedelta(days=40))
    recent_failed = failed_photo(2, timedelta(days=10))
    untracked = world["quarantine"].write(b"synthetic stray bytes").key
    before = files(world["quarantine"]) | files(world["evidence"])

    # Dry run (also the command's default): nothing changes.
    dry = photo_cleanup.plan(**stores)
    assert {(d.key, d.action) for d in dry if d.action == "delete"} == {(old_orphan, "delete")}
    reasons = {d.key: d.reason for d in dry}
    assert reasons[ready.object_key] == reasons[attached.object_key] == "published_derivative"
    assert reasons[ready.quarantine_key] == "original_of_ready_photo_retention_undecided"
    assert reasons[stopped.quarantine_key] == reasons[stopped_orphan] == "photo_processing_or_needs_attention"
    assert reasons[young_orphan] == "within_24h_orphan_grace"
    assert reasons[old_failed.quarantine_key] == "backup_safety_not_established"
    assert reasons[recent_failed.quarantine_key] == "within_35d_backup_retention_window"
    assert reasons[untracked] == "untracked_backup_safety_not_established"
    out = io.StringIO()
    call_command("photo_cleanup", stdout=out)
    assert json.loads(out.getvalue())["mode"] == "dry_run"
    assert files(world["quarantine"]) | files(world["evidence"]) == before

    # A backup horizon before the failure does not establish safety; one after it does.
    early = photo_cleanup.plan(**stores, backups_taken_after=now - timedelta(days=41))
    assert {d.key for d in early if d.action == "delete"} == {old_orphan}
    horizon = now - timedelta(days=36)
    decisions = photo_cleanup.plan(**stores, backups_taken_after=horizon)
    assert {d.key for d in decisions if d.action == "delete"} == {old_orphan, old_failed.quarantine_key}

    photo_cleanup.execute(decisions, **stores, backups_taken_after=horizon)
    deleted = {d.key for d in decisions if d.outcome == "deleted"}
    assert deleted == {old_orphan, old_failed.quarantine_key}
    assert (files(world["quarantine"]) | files(world["evidence"])) == before - deleted
    old_failed.refresh_from_db()
    assert old_failed.quarantine_deleted_at is not None
    assert PhotoDerivativeObject.objects.get(object_key=old_orphan).deleted_at is not None
    # Published and attached evidence still verify.
    from cases.photo_evidence import _reference

    for photo in (ready, attached):
        world["evidence"].verify(_reference(photo))
    # Rerunning finds nothing more to delete.
    assert not [d for d in photo_cleanup.plan(**stores, backups_taken_after=horizon) if d.action == "delete"]


def test_execute_rechecks_each_decision_under_the_lock(world):
    stores = {"quarantine": world["quarantine"], "evidence": world["evidence"]}
    photo = ready_photo(world, seed=90)
    ref = world["evidence"].write(noise_png(91))
    record = PhotoDerivativeObject.objects.create(
        photo=photo, job_id=job_for(photo).pk, attempt=1, object_key=ref.key,
        object_size=ref.size, object_sha256=ref.sha256,
    )  # fmt: skip
    PhotoDerivativeObject.objects.filter(pk=record.pk).update(created_at=timezone.now() - timedelta(days=2))
    decisions = photo_cleanup.plan(**stores)
    assert [d.key for d in decisions if d.action == "delete"] == [ref.key]
    Job.objects.filter(pk=job_for(photo).pk).update(status="queued")  # Became active after planning.
    photo_cleanup.execute(decisions, **stores)
    decision = next(d for d in decisions if d.key == ref.key)
    assert decision.outcome == "retained_on_recheck"
    assert decision.reason == "photo_processing_or_needs_attention"
    world["evidence"].verify(ref)
