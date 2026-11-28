import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command

from cases.services import open_case, screen_inventory
from common.scoping import TenantContext
from inventory.services import commit_import, create_import
from tests.conftest import csrf_token, make_member, signed_in
from tests.t00 import T00_MAPPING, csv_bytes

pytestmark = pytest.mark.django_db


@pytest.fixture
def tenant_a_case(tenant_a):
    """Tenant A imported, screened and opened a case through the services."""
    call_command("load_cpsc_fixture", verbosity=0)
    user, membership = make_member(tenant_a, "op@a.test", operator=True)
    ctx = TenantContext(user=user, tenant=tenant_a, membership=membership)
    staged = create_import(ctx, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
    commit_import(
        ctx,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        exclude_invalid_rows=True,
    )
    candidate = screen_inventory(ctx)[0].candidates[0]
    case, _ = open_case(ctx, candidate.id, reason="A's case")
    return {"case": case, "candidate": candidate, "import": staged}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/cases"),
        ("post", "/api/v1/cases"),
        ("get", "/api/v1/cases/00000000-0000-0000-0000-000000000000"),
        ("post", "/api/v1/screenings"),
        ("post", "/api/v1/inventory/imports"),
        ("post", "/api/v1/inventory/imports/inspect"),
        ("get", "/api/v1/inventory/imports/00000000-0000-0000-0000-000000000000"),
        ("post", "/api/v1/inventory/imports/00000000-0000-0000-0000-000000000000/commit"),
    ],
)
def test_unauthenticated_requests_get_401(api_client, method, path):
    assert getattr(api_client, method)(path).status_code == 401


def test_other_workspace_cannot_read_or_use_tenant_a_records(api_client, tenant_a_case, tenant_b):
    user, _ = make_member(tenant_b, "op@b.test", operator=True, reviewer=True, owner=True)
    signed_in(api_client, user, tenant_b)
    case, candidate, staged = tenant_a_case["case"], tenant_a_case["candidate"], tenant_a_case["import"]

    assert api_client.get(f"/api/v1/cases/{case.id}").status_code == 404
    assert api_client.get(f"/api/v1/inventory/imports/{staged.id}").status_code == 404
    commit = api_client.post(
        f"/api/v1/inventory/imports/{staged.id}/commit",
        {"expected_file_sha256": staged.file_sha256, "expected_mapping_sha256": staged.mapping_sha256},
        format="json",
        HTTP_IDEMPOTENCY_KEY="cross-tenant-1",
    )
    assert commit.status_code == 404
    opened = api_client.post(
        "/api/v1/cases", {"candidate_id": str(candidate.id), "reason": "x"}, format="json"
    )
    assert opened.status_code == 404
    assert api_client.get("/api/v1/cases").json()["results"] == []
    assert api_client.post("/api/v1/screenings").json()["results"] == []
    body = api_client.get(f"/api/v1/cases/{case.id}").content.decode()
    assert "0004170" not in body and "H7131" not in body


def test_cursor_from_another_workspace_is_rejected(api_client, tenant_a_case, tenant_a, tenant_b):
    from django.core import signing

    user, _ = make_member(tenant_b, "op@b.test", operator=True)
    signed_in(api_client, user, tenant_b)
    forged = signing.dumps(
        {"t": str(tenant_a.id), "c": "2099-01-01T00:00:00+00:00", "i": str(tenant_a_case["case"].id)},
        salt="recall-relay.cursor.cases",
    )

    response = api_client.get(f"/api/v1/cases?cursor={forged}")
    assert response.status_code == 400


@pytest.mark.parametrize("roles", [{"reviewer": True}, {"owner": True}])
def test_non_operators_cannot_import_screen_or_open(api_client, tenant_a_case, tenant_a, roles):
    user, _ = make_member(tenant_a, "nonop@a.test", **roles)
    signed_in(api_client, user, tenant_a)
    upload = {
        "file": SimpleUploadedFile("x.csv", csv_bytes(), "text/csv"),
        "mapping": json.dumps(T00_MAPPING),
    }

    assert api_client.post("/api/v1/inventory/imports", upload, format="multipart").status_code == 403
    assert api_client.post("/api/v1/screenings").status_code == 403
    opened = api_client.post(
        "/api/v1/cases", {"candidate_id": str(tenant_a_case["candidate"].id), "reason": "x"}, format="json"
    )
    assert opened.status_code == 403
    assert opened.json()["error"]["code"] == "ROLE_REQUIRED"
    # Any member may still read the workspace's cases.
    assert api_client.get(f"/api/v1/cases/{tenant_a_case['case'].id}").status_code == 200


def test_mutations_require_csrf(csrf_client, tenant_a_case, tenant_a):
    user, _ = make_member(tenant_a, "op2@a.test", operator=True)
    signed_in(csrf_client, user, tenant_a)
    candidate_id = str(tenant_a_case["candidate"].id)

    assert csrf_client.post("/api/v1/screenings").status_code == 403
    assert (
        csrf_client.post(
            "/api/v1/cases", {"candidate_id": candidate_id, "reason": "x"}, format="json"
        ).status_code
        == 403
    )
    token = csrf_token(csrf_client)
    assert csrf_client.post("/api/v1/screenings", HTTP_X_CSRFTOKEN=token).status_code == 200


def test_revoked_member_loses_case_access(api_client, tenant_a_case, tenant_a):
    from django.utils import timezone

    user, membership = make_member(tenant_a, "leaver@a.test", operator=True)
    signed_in(api_client, user, tenant_a)
    assert api_client.get(f"/api/v1/cases/{tenant_a_case['case'].id}").status_code == 200

    membership.revoked_at = timezone.now()
    membership.save()

    assert api_client.get(f"/api/v1/cases/{tenant_a_case['case'].id}").status_code == 403
    assert api_client.get("/api/v1/cases").status_code == 403
