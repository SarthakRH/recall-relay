"""T08: photo status/list and explicit attachment of a ready photo as case evidence. Synthetic images,
temporary local storage, the real T06 runner and real decode child processes; no network or S3."""

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from cases import photo_views
from cases.models import Evidence, PhotoEvidence, Proposal
from cases.photo_evidence import create_pending_photo, mark_photo_ready
from common import image_sandbox
from common.models import ImmutableRowError
from common.storage import LocalStorage
from jobs import queue
from jobs.models import Job
from tests.conftest import make_member, signed_in
from tests.security.test_t08_photo_processing import job_for, png_with_metadata, run, upload
from tests.t05 import exact_case, refreshed, with_evidence

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def world(tenant_a, tmp_path, monkeypatch):
    case_world = exact_case(tenant_a)
    quarantine = LocalStorage(tmp_path / "quarantine")
    evidence = LocalStorage(tmp_path / "evidence")
    monkeypatch.setattr(photo_views, "get_quarantine_storage", lambda: quarantine)
    monkeypatch.setattr(photo_views, "get_photo_storage", lambda: evidence)
    return {**case_world, "quarantine": quarantine, "evidence": evidence}


def ready_photo(world) -> PhotoEvidence:
    photo = upload(world, png_with_metadata())
    assert run(photo) == "succeeded"
    photo.refresh_from_db()
    assert photo.status == "ready"
    return photo


def attach_url(world, photo):
    return reverse("case-photo-attach", kwargs={"case_id": world["case"].pk, "photo_id": photo.pk})


def status_url(world, photo):
    return reverse("case-photo-status", kwargs={"case_id": world["case"].pk, "photo_id": photo.pk})


def list_url(world):
    return reverse("case-photo-upload", kwargs={"case_id": world["case"].pk})


def attach(client, world, photo, *, key="photo-attach-key-0001", version=None, **extra):
    body = {
        "expected_version": version or refreshed(world["case"]).version,
        "caption": "Synthetic label photo, model visible",
        "origin": "stock_check",
        **extra,
    }
    return client.post(attach_url(world, photo), body, format="json", HTTP_IDEMPOTENCY_KEY=key)


def code(response) -> str:
    return response.json()["error"]["code"]


def as_operator(client, world):
    return signed_in(client, world["operator"].user, world["case"].tenant)


def assert_nothing_attached(world, version_before):
    assert not Evidence.objects.filter(kind="photo").exists()
    assert refreshed(world["case"]).version == version_before
    assert not AuditEvent.objects.filter(action="evidence.photo_attached").exists()


def test_ready_photo_attaches_with_provenance_version_audit_and_invalidation(world, api_client):
    # This positive setup must satisfy T07; the shared signed_in default stays unverified.
    supporting = with_evidence(world)
    signed_in(api_client, world["reviewer"].user, world["case"].tenant, mfa=True)
    assert api_client.get(reverse("auth-me")).json()["mfa_verified"] is True
    proposed = api_client.post(
        reverse("case-proposals", kwargs={"case_id": world["case"].pk}),
        {"type": "internal_hold", "reason": "Synthetic reviewed label", "quantity": 4,
         "assignee_id": str(world["operator"].user.pk), "evidence_ids": [str(supporting.pk)],
         "expected_version": refreshed(world["case"]).version}, format="json",
    )
    assert proposed.status_code == 201, proposed.json()
    proposal = Proposal.objects.get(pk=proposed.json()["proposal_id"])
    photo = ready_photo(world)
    version = refreshed(world["case"]).version
    client = as_operator(api_client, world)

    listed = client.get(list_url(world)).json()["results"]
    assert [p["state"] for p in listed] == ["ready"] and listed[0]["can_attach"] is True

    response = attach(client, world, photo, version=version)
    assert response.status_code == 201, response.json()
    evidence = Evidence.objects.get(pk=response.json()["evidence_id"])
    assert evidence.kind == "photo" and evidence.photo_id == photo.pk
    snapshot = evidence.photo_provenance
    assert snapshot["original_sha256"] == photo.original_sha256 != photo.object_sha256
    assert snapshot["derivative_sha256"] == photo.object_sha256
    transformation = snapshot["transformation"]
    assert transformation["derivative_sha256"] == photo.object_sha256
    assert transformation["original_sha256"] == photo.original_sha256
    assert transformation["pipeline_version"] == 1 and transformation["is_safety_assessment"] is False
    assert transformation["job_id"] == str(job_for(photo).pk)
    assert "object_key" not in str(snapshot) and photo.object_key not in str(snapshot)

    case = refreshed(world["case"])
    assert case.version == version + 1
    proposal.refresh_from_db()
    assert proposal.status == Proposal.Status.INVALIDATED
    event = AuditEvent.objects.get(action="evidence.photo_attached")
    assert event.object_id == evidence.pk and event.case_version == case.version
    assert event.metadata["derivative_sha256"] == photo.object_sha256

    detail = response.json()["case"]
    item = next(e for e in detail["evidence"] if e["id"] == str(evidence.pk))
    assert item["kind"] == "photo" and item["photo"]["derivative_sha256"] == photo.object_sha256
    assert detail["version"] == case.version
    status = client.get(status_url(world, photo)).json()
    assert status["state"] == "attached" and status["evidence_id"] == str(evidence.pk)
    assert status["can_attach"] is False

    with pytest.raises(ImmutableRowError):
        evidence.save()


def test_replay_is_single_and_a_second_attach_conflicts(world, api_client):
    photo = ready_photo(world)
    client = as_operator(api_client, world)
    version = refreshed(world["case"]).version
    first = attach(client, world, photo, version=version)
    replay = attach(client, world, photo, version=version)
    assert first.status_code == replay.status_code == 201
    assert first.json()["evidence_id"] == replay.json()["evidence_id"]
    again = attach(client, world, photo, key="photo-attach-key-0002")
    assert again.status_code == 409 and code(again) == "PHOTO_ALREADY_ATTACHED"
    assert Evidence.objects.filter(kind="photo").count() == 1


def test_pending_and_failed_photos_cannot_be_attached(world, api_client):
    pending = upload(world, png_with_metadata())
    failed = upload(world, b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x01" * 2 + b"x" * 20)
    job_for(pending).delete()  # Keep `pending` pending; process only `failed`.
    assert run(failed) == "succeeded"
    failed.refresh_from_db()
    assert failed.status == "failed"
    client = as_operator(api_client, world)
    version = refreshed(world["case"]).version
    for photo, key in ((pending, "photo-attach-pending-1"), (failed, "photo-attach-failed-01")):
        response = attach(client, world, photo, key=key)
        assert response.status_code == 422 and code(response) == "PHOTO_NOT_READY"
    assert_nothing_attached(world, version)


@pytest.mark.parametrize("change", ["tamper", "delete"])
def test_tampered_or_missing_derivative_is_never_accepted(world, api_client, change):
    photo = ready_photo(world)
    path = world["evidence"].root / photo.object_key  # Keys are "objects/<hex>".
    if change == "tamper":
        path.write_bytes(path.read_bytes() + b"tampered")
    else:
        path.unlink()
    version = refreshed(world["case"]).version
    response = attach(as_operator(api_client, world), world, photo, version=version)
    assert response.status_code == 422 and code(response) == "PHOTO_VERIFICATION_FAILED"
    assert_nothing_attached(world, version)


def test_a_photo_without_a_processing_record_is_refused(world, api_client):
    derivative = world["evidence"].write(png_with_metadata())
    photo = create_pending_photo(
        world["operator"],
        world["case"].pk,
        reference=derivative,
        original_sha256="a" * 64,
        media_type="image/png",
    )
    mark_photo_ready(world["operator"], world["case"].pk, photo.pk, world["evidence"])
    version = refreshed(world["case"]).version
    response = attach(as_operator(api_client, world), world, photo, version=version)
    assert response.status_code == 422 and code(response) == "PHOTO_PROVENANCE_MISSING"
    assert_nothing_attached(world, version)


def test_stale_version_role_membership_and_tenant_are_enforced(world, api_client, tenant_b):
    photo = ready_photo(world)
    version = refreshed(world["case"]).version

    stale = attach(
        as_operator(api_client, world), world, photo, version=version + 5, key="photo-stale-key-001"
    )
    assert stale.status_code == 409 and code(stale) == "CASE_VERSION_CONFLICT"

    signed_in(api_client, world["reviewer"].user, world["case"].tenant)
    assert attach(api_client, world, photo, key="photo-reviewer-key-1").status_code == 403
    assert api_client.get(status_url(world, photo)).status_code == 200  # Reviewers may view.
    assert api_client.get(status_url(world, photo)).json()["can_attach"] is False

    other_operator, _ = make_member(tenant_b, "operator@b.test", operator=True)
    signed_in(api_client, other_operator, tenant_b)  # An operator elsewhere sees nothing here.
    assert attach(api_client, world, photo, key="photo-other-tenant-1").status_code == 404
    assert api_client.get(status_url(world, photo)).status_code == 404
    assert api_client.get(list_url(world)).status_code == 404

    client = as_operator(api_client, world)
    world["operator"].membership.revoked_at = timezone.now()
    world["operator"].membership.save(update_fields=["revoked_at"])
    assert attach(client, world, photo, key="photo-revoked-key-01").status_code == 403
    assert client.get(status_url(world, photo)).status_code == 403
    assert_nothing_attached(world, version)


def test_exhausted_or_missing_jobs_need_attention_not_progress(world, api_client, monkeypatch):
    client = as_operator(api_client, world)
    queued = upload(world, png_with_metadata())
    assert client.get(status_url(world, queued)).json()["state"] == "processing"

    def unavailable(data, **kwargs):
        raise image_sandbox.SandboxRejected("resource_limit_unavailable")

    monkeypatch.setattr("cases.photo_processing.prepare_in_sandbox", unavailable)
    assert run(queued) == "dead"
    body = client.get(status_url(world, queued)).json()
    assert body["status"] == "pending"
    assert body["state"] == "needs_attention" and body["attention_code"] == "resource_limit_unavailable"
    assert body["can_attach"] is False

    queue.operator_retry(job_for(queued).pk, actor=world["operator"].user, reason="Synthetic retry")
    assert client.get(status_url(world, queued)).json()["state"] == "processing"

    orphan = upload(world, png_with_metadata())
    Job.objects.filter(pk=job_for(orphan).pk).delete()
    body = client.get(status_url(world, orphan)).json()
    assert body["state"] == "needs_attention" and body["attention_code"] == "processing_job_missing"


def test_photo_list_is_bounded_and_paginated(world, api_client):
    first = upload(world, png_with_metadata())
    second = upload(world, png_with_metadata(size=(5, 5)))
    client = as_operator(api_client, world)
    page = client.get(list_url(world), {"limit": 1}).json()
    assert [p["photo_id"] for p in page["results"]] == [str(second.pk)] and page["has_more"] is True
    rest = client.get(list_url(world), {"limit": 1, "cursor": page["next_cursor"]}).json()
    assert [p["photo_id"] for p in rest["results"]] == [str(first.pk)] and rest["has_more"] is False
    assert "object_key" not in str(page) and "quarantine" not in str(page)


def test_database_requires_photo_evidence_to_name_a_photo(world):
    case = refreshed(world["case"])
    with pytest.raises(IntegrityError), transaction.atomic():
        Evidence.objects.create(
            tenant=case.tenant,
            case=case,
            kind="photo",
            text="No photo",
            content_sha256="0" * 64,
            origin="stock_check",
            captured_at=timezone.now(),
            source_actor=world["operator"].user,
        )
