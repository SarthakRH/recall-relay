"""The T04 browser path over HTTP: upload -> preview -> commit -> screen -> open case -> read case."""

import json

import jsonschema
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command

from cases.models import Case
from common.models import IdempotencyRecord
from inventory.models import InventoryItem
from jobs.models import Job
from tests.conftest import csrf_token, make_member, signed_in
from tests.openapi_spec import schema
from tests.t00 import T00_MAPPING, csv_bytes

pytestmark = pytest.mark.django_db


@pytest.fixture
def notice(db):
    call_command("load_cpsc_fixture", verbosity=0)


@pytest.fixture
def operator(csrf_client, tenant_a):
    user, _ = make_member(tenant_a, "op@a.test", operator=True)
    signed_in(csrf_client, user, tenant_a)
    token = csrf_token(csrf_client)
    csrf_client.credentials(HTTP_X_CSRFTOKEN=token)
    return csrf_client


def upload(client, path, data=None, **fields):
    payload = {
        "file": SimpleUploadedFile("syn-heater-batch-001.csv", data or csv_bytes(), "text/csv"),
        **fields,
    }
    return client.post(path, payload, format="multipart")


def stage(client):
    response = upload(client, "/api/v1/inventory/imports", mapping=json.dumps(T00_MAPPING))
    assert response.status_code == 201, response.content
    return response.json()


def run_jobs():
    """T06: the commit is applied by the job worker; run it inline for these API tests."""
    from jobs.runner import run_until_idle

    return run_until_idle("test-inline")


def commit(client, staged, key="commit-key-0001", exclude=True, run=True):
    body = {
        "expected_file_sha256": staged["file_sha256"],
        "expected_mapping_sha256": staged["mapping_sha256"],
        "exclude_invalid_rows": exclude,
    }
    response = client.post(
        f"/api/v1/inventory/imports/{staged['id']}/commit", body, format="json", HTTP_IDEMPOTENCY_KEY=key
    )
    if run and response.status_code == 202:
        run_jobs()
    return response


def test_inspect_suggests_the_t00_mapping_without_storing_anything(operator):
    response = upload(operator, "/api/v1/inventory/imports/inspect")

    assert response.status_code == 200
    body = response.json()
    assert body["file_errors"] == []
    assert body["suggested_mapping"] == T00_MAPPING
    assert "data_origin" in body["header"]
    from inventory.models import InventoryImport

    assert InventoryImport.objects.count() == 0


def test_preview_shows_row_errors_and_labels(operator):
    staged = stage(operator)

    assert (staged["status"], staged["row_count"], staged["error_row_count"]) == ("previewed", 5, 1)
    bad = [row for row in staged["rows"] if row["errors"]]
    assert bad[0]["row_number"] == 6 and "Duplicate external_id" in bad[0]["errors"][0]
    assert {row["data_origin"] for row in staged["rows"]} == {"SYNTHETIC DEMO DATA - NOT REAL STOCK"}
    assert staged["rows"][0]["values"]["external_id"] == "0004170"
    assert InventoryItem.objects.count() == 0


def test_full_browser_path(operator, notice):
    staged = stage(operator)

    refused = commit(operator, staged, key="commit-key-refused", exclude=False)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "IMPORT_HAS_ROW_ERRORS"

    jsonschema.validate(staged, schema("ImportPreview"))
    accepted = commit(operator, staged, run=False)
    assert accepted.status_code == 202
    jsonschema.validate(accepted.json(), schema("CommitAccepted"))
    assert accepted.json()["job"]["status"] == "queued"
    assert accepted.json()["import"]["status"] == "previewed"  # Nothing applied by the request itself.
    assert InventoryItem.objects.count() == 0

    outcomes = run_jobs()
    assert [outcome for _, outcome in outcomes] == ["succeeded", "succeeded"]  # Commit, then screening.
    polled = operator.get(f"/api/v1/inventory/imports/{staged['id']}").json()
    jsonschema.validate(polled, schema("ImportPreview"))
    assert polled["status"] == "committed" and polled["commit_summary"]["items_created"] == 4
    assert polled["commit_job"]["status"] == "succeeded" and polled["screening_job"]["status"] == "succeeded"

    screening = operator.post("/api/v1/screenings")
    assert screening.status_code == 200
    kinds = {r["external_id"]: [c["kind"] for c in r["candidates"]] for r in screening.json()["results"]}
    assert kinds == {
        "0004170": ["exact"],
        "0004171": ["ambiguous"],
        "0004172": ["conflicting"],
        "0004173": ["missing_identifiers"],
    }
    first = next(r for r in screening.json()["results"] if r["external_id"] == "0004172")["candidates"][0]
    assert first["case_id"] is None

    opened = operator.post(
        "/api/v1/cases", {"candidate_id": first["id"], "reason": "Browser test"}, format="json"
    )
    assert opened.status_code == 201
    case_id = opened.json()["case"]["id"]
    again = operator.post("/api/v1/cases", {"candidate_id": first["id"], "reason": "Again"}, format="json")
    assert again.status_code == 200 and again.json()["created"] is False
    assert again.json()["case"]["id"] == case_id

    rescreen = operator.post("/api/v1/screenings").json()
    row = next(r for r in rescreen["results"] if r["external_id"] == "0004172")
    assert row["candidates"][0]["case_id"] == case_id

    detail = operator.get(f"/api/v1/cases/{case_id}")
    assert detail.status_code == 200
    case = detail.json()
    jsonschema.validate(case, schema("CaseDetail"))
    assert case["kind"] == "conflicting" and case["status"] == "open" and case["stale"] is False
    assert case["stock"]["identifiers"]["alternate_model"] == "H7143"
    assert case["stock"]["data_origin"] == "SYNTHETIC DEMO DATA - NOT REAL STOCK"
    assert case["notice"]["recall_number"] == "25036"
    assert [i["value"] for i in case["notice"]["identifiers"]][:2] == ["H7130", "H7130101"]
    assert "not live monitoring" in case["notice"]["coverage_note"]
    # An operator-only member may gather evidence but cannot draft or decide proposals (T05).
    assert case["available_actions"] == ["add_evidence", "request_evidence"]
    assert case["hold"] is None and case["proposals"] == []

    listing = operator.get("/api/v1/cases")
    assert listing.status_code == 200
    jsonschema.validate(listing.json(), schema("Page"))
    jsonschema.validate(listing.json()["results"][0], schema("CaseSummary"))
    assert [c["id"] for c in listing.json()["results"]] == [case_id]


def test_commit_requires_idempotency_key_and_replays(operator, notice):
    staged = stage(operator)
    body = {
        "expected_file_sha256": staged["file_sha256"],
        "expected_mapping_sha256": staged["mapping_sha256"],
        "exclude_invalid_rows": True,
    }
    url = f"/api/v1/inventory/imports/{staged['id']}/commit"

    missing = operator.post(url, body, format="json")
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    first = commit(operator, staged, key="same-key-123")
    replay = commit(operator, staged, key="same-key-123")
    assert first.status_code == 202
    assert replay.status_code == 202
    assert replay["Idempotent-Replayed"] == "true"
    assert replay.json() == first.json()

    conflict = operator.post(
        url, {**body, "exclude_invalid_rows": False}, format="json", HTTP_IDEMPOTENCY_KEY="same-key-123"
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert InventoryItem.objects.count() == 4
    assert IdempotencyRecord.objects.count() == 1


@pytest.mark.parametrize("field", ["expected_file_sha256", "expected_mapping_sha256"])
def test_new_commit_key_checks_hashes_after_import_was_committed(operator, field):
    staged = stage(operator)
    first = commit(operator, staged, key="original-commit-key")
    assert first.status_code == 202
    assert InventoryItem.objects.count() == 4
    body = {
        "expected_file_sha256": staged["file_sha256"],
        "expected_mapping_sha256": staged["mapping_sha256"],
        "exclude_invalid_rows": True,
    }
    url = f"/api/v1/inventory/imports/{staged['id']}/commit"
    wrong = operator.post(
        url, {**body, field: "0" * 64}, format="json", HTTP_IDEMPOTENCY_KEY=f"new-key-{field}"
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "IMPORT_CONFLICT"
    assert IdempotencyRecord.objects.count() == 1
    assert Job.objects.filter(kind="inventory.commit_import").count() == 1

    replay = operator.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="original-commit-key")
    assert replay.status_code == 202
    assert replay["Idempotent-Replayed"] == "true"
    assert replay.json() == first.json()


@pytest.mark.parametrize("stopped_status", [Job.Status.DEAD, Job.Status.CANCELLED])
def test_new_commit_key_rejects_stopped_job_but_recorded_key_replays(operator, stopped_status):
    staged = stage(operator)
    first = commit(operator, staged, key="original-stopped-key", run=False)
    assert first.status_code == 202
    Job.objects.filter(pk=first.json()["job"]["id"]).update(
        status=stopped_status, last_error_code="synthetic_stop"
    )
    body = {
        "expected_file_sha256": staged["file_sha256"],
        "expected_mapping_sha256": staged["mapping_sha256"],
        "exclude_invalid_rows": True,
    }
    url = f"/api/v1/inventory/imports/{staged['id']}/commit"
    new_key = operator.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="new-stopped-key")
    assert new_key.status_code == 409
    assert new_key.json()["error"]["code"] == "IMPORT_CONFLICT"
    assert "operator can retry" in new_key.json()["error"]["message"].lower()

    replay = operator.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="original-stopped-key")
    assert replay.status_code == 202
    assert replay["Idempotent-Replayed"] == "true"
    assert replay.json() == first.json()
    assert IdempotencyRecord.objects.count() == 1
    assert InventoryItem.objects.count() == 0


def test_upload_limits_and_bad_input(operator, settings):
    import inventory.views as views

    too_big = upload(operator, "/api/v1/inventory/imports/inspect", data=b"a" * (views.MAX_FILE_BYTES + 1))
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    no_file = operator.post("/api/v1/inventory/imports", {"mapping": "{}"}, format="multipart")
    assert no_file.status_code == 400

    bad_mapping = upload(operator, "/api/v1/inventory/imports", mapping="not json")
    assert bad_mapping.status_code == 400

    latin = upload(
        operator,
        "/api/v1/inventory/imports",
        data="a,b\nCaf\xe9,1\n".encode("latin-1"),
        mapping=json.dumps(T00_MAPPING),
    )
    assert latin.status_code == 201
    assert latin.json()["status"] == "rejected"
    assert "not valid UTF-8" in latin.json()["file_errors"][0]


def test_file_name_is_sanitized(operator):
    payload = {
        "file": SimpleUploadedFile("..\\..\\evil<script>.csv", csv_bytes(), "text/csv"),
        "mapping": json.dumps(T00_MAPPING),
    }
    response = operator.post("/api/v1/inventory/imports", payload, format="multipart")

    assert response.json()["file_name"] == "evil_script_.csv"


def test_case_list_cursor_pagination(operator, notice):
    commit(operator, stage(operator))
    for result in operator.post("/api/v1/screenings").json()["results"]:
        operator.post(
            "/api/v1/cases", {"candidate_id": result["candidates"][0]["id"], "reason": "r"}, format="json"
        )

    page1 = operator.get("/api/v1/cases?limit=3").json()
    page2 = operator.get(f"/api/v1/cases?limit=3&cursor={page1['next_cursor']}").json()

    assert page1["has_more"] is True and len(page1["results"]) == 3
    assert page2["has_more"] is False and page2["next_cursor"] is None
    ids = [c["id"] for c in page1["results"] + page2["results"]]
    assert len(ids) == len(set(ids)) == Case.objects.count() == 4

    tampered = operator.get(f"/api/v1/cases?cursor={page1['next_cursor']}x")
    assert tampered.status_code == 400
    assert tampered.json()["error"]["code"] == "INVALID"
    assert "cursor" in tampered.json()["error"]["details"]["fields"]
