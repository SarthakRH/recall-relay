import uuid

import pytest

from common.scoping import SESSION_TENANT_KEY
from tests.conftest import make_member, signed_in

pytestmark = pytest.mark.django_db


def test_me_lists_only_active_memberships(api_client, owner_a, tenant_b):
    user, _ = owner_a
    make_member(tenant_b, user.email, operator=True, user=user)
    other = make_member(tenant_b, "someone@b.test", owner=True)[1]
    signed_in(api_client, user, mfa=False)

    body = api_client.get("/api/v1/auth/me").json()

    slugs = sorted(m["tenant_slug"] for m in body["memberships"])
    assert slugs == ["tenant-a", "tenant-b"]
    assert str(other.id) not in str(body)
    assert body["mfa_verified"] is False


def test_select_tenant_with_membership(api_client, owner_a, tenant_a):
    user, _ = owner_a
    signed_in(api_client, user, mfa=False)
    response = api_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(tenant_a.id)}, format="json")

    assert response.status_code == 200
    assert response.json()["selected_tenant_id"] == str(tenant_a.id)


def test_select_foreign_tenant_looks_like_missing_tenant(api_client, owner_a, owner_b, tenant_b):
    user, _ = owner_a
    signed_in(api_client, user, mfa=False)

    foreign = api_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(tenant_b.id)}, format="json")
    missing = api_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(uuid.uuid4())}, format="json")

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error"]["code"] == missing.json()["error"]["code"] == "NOT_FOUND"
    assert SESSION_TENANT_KEY not in api_client.session


def test_scoped_endpoint_requires_a_selected_tenant(api_client, owner_a):
    user, _ = owner_a
    signed_in(api_client, user, mfa=False)
    response = api_client.get("/api/v1/tenant")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TENANT_NOT_SELECTED"


def test_tampered_session_tenant_is_rejected(api_client, owner_a, tenant_b, owner_b):
    """Even if the session somehow names another tenant, the membership check refuses it."""
    user, _ = owner_a
    signed_in(api_client, user, tenant_b)
    response = api_client.get("/api/v1/tenant")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "NO_ACTIVE_MEMBERSHIP"
    assert "Tenant B" not in response.content.decode()


def test_client_supplied_tenant_id_is_ignored(api_client, owner_a, tenant_a, tenant_b, owner_b):
    user, _ = owner_a
    signed_in(api_client, user, tenant_a, mfa=True)

    response = api_client.get(f"/api/v1/members?tenant_id={tenant_b.id}", HTTP_X_TENANT_ID=str(tenant_b.id))

    assert response.status_code == 200
    emails = {row["email"] for row in response.json()["results"]}
    assert emails == {"owner@a.test"}


def test_cross_tenant_member_id_returns_404(api_client, owner_a, tenant_a, owner_b):
    user, _ = owner_a
    _, foreign_membership = owner_b
    signed_in(api_client, user, tenant_a, mfa=True)

    response = api_client.get(f"/api/v1/members/{foreign_membership.id}")

    assert response.status_code == 404
    assert "owner@b.test" not in response.content.decode()


@pytest.mark.parametrize("bad_id", ["not-a-uuid", "1", "' OR 1=1 --"])
def test_malformed_member_id_returns_404(api_client, owner_a, tenant_a, bad_id):
    user, _ = owner_a
    signed_in(api_client, user, tenant_a, mfa=True)

    assert api_client.get(f"/api/v1/members/{bad_id}").status_code == 404


def test_member_list_is_scoped_to_selected_tenant(api_client, owner_a, operator_a, tenant_a, owner_b):
    user, _ = owner_a
    signed_in(api_client, user, tenant_a, mfa=True)

    body = api_client.get("/api/v1/members").json()

    assert {row["email"] for row in body["results"]} == {"owner@a.test", "operator@a.test"}
    assert body["has_more"] is False


def test_switching_tenant_changes_scope(api_client, owner_a, tenant_a, tenant_b):
    user, _ = owner_a
    make_member(tenant_b, user.email, owner=True, user=user)
    signed_in(api_client, user, tenant_a)
    assert api_client.get("/api/v1/tenant").json()["tenant_slug"] == "tenant-a"

    api_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(tenant_b.id)}, format="json")

    assert api_client.get("/api/v1/tenant").json()["tenant_slug"] == "tenant-b"
