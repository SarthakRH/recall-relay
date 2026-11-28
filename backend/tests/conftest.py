import pytest
from rest_framework.test import APIClient

from accounts.models import Membership, Tenant, User

TEST_PASSWORD = "test-only-Passphrase-4829"  # Test value; never a real credential.


@pytest.fixture
def tenant_a(db):
    return Tenant.objects.create(name="Tenant A (synthetic)", slug="tenant-a")


@pytest.fixture
def tenant_b(db):
    return Tenant.objects.create(name="Tenant B (synthetic)", slug="tenant-b")


def make_member(tenant, email, *, operator=False, reviewer=False, owner=False, user=None):
    if not (operator or reviewer or owner):
        operator = True
    user = user or User.objects.filter(email=email).first() or User.objects.create_user(email, TEST_PASSWORD)
    membership = Membership.objects.filter(tenant=tenant, user=user).first()
    if membership is None:
        membership = Membership.objects.create(
            tenant=tenant, user=user, is_operator=operator, is_reviewer=reviewer, is_owner=owner
        )
    return user, membership


@pytest.fixture
def owner_a(tenant_a):
    return make_member(tenant_a, "owner@a.test", owner=True)


@pytest.fixture
def operator_a(tenant_a):
    return make_member(tenant_a, "operator@a.test", operator=True)


@pytest.fixture
def owner_b(tenant_b):
    return make_member(tenant_b, "owner@b.test", owner=True, reviewer=True)


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def csrf_client():
    """Client that enforces CSRF exactly as a browser session would."""
    return APIClient(enforce_csrf_checks=True)


def signed_in(client, user, tenant=None, mfa=False):
    import time
    client.force_login(user)
    session = client.session
    session['login_time'] = time.time()
    session['last_activity'] = time.time()
    if mfa:
        session['mfa_time'] = time.time()
        from django_otp.plugins.otp_totp.models import TOTPDevice
        device, _ = TOTPDevice.objects.get_or_create(user=user, name="test", confirmed=True)
        from django_otp import DEVICE_ID_SESSION_KEY
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
    if tenant is not None:
        from common.scoping import SESSION_TENANT_KEY
        session[SESSION_TENANT_KEY] = str(tenant.id)
    session.save()
    return client


def csrf_token(client) -> str:
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    return response.json()["csrf_token"]
