import time

import pytest
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice


def login(api_client, user):
    from django_otp import DEVICE_ID_SESSION_KEY

    api_client.force_login(user)
    session = api_client.session
    session.pop(DEVICE_ID_SESSION_KEY, None)
    session['login_time'] = time.time()
    session['last_activity'] = time.time()
    session.save()

@pytest.mark.django_db
def test_totp_enrollment_and_verification(api_client, owner_a):
    user, _ = owner_a
    login(api_client, user)

    # Setup
    resp = api_client.post(reverse("mfa-setup-start"))
    assert resp.status_code == 200
    assert "secret" in resp.data

    device = TOTPDevice.objects.get(user=user, confirmed=False)
    from base64 import b32decode
    from urllib.parse import parse_qs, urlparse
    assert resp.data["secret"] == parse_qs(urlparse(resp.data["uri"]).query)["secret"][0]
    assert b32decode(resp.data["secret"]) == device.bin_key
    # Generate token
    from django_otp.oath import totp
    token = totp(device.bin_key)

    # Confirm
    resp = api_client.post(reverse("mfa-setup-confirm"), {"code": str(token).zfill(6)})
    assert resp.status_code == 200
    assert "recovery_codes" in resp.data

    device.refresh_from_db()
    assert device.confirmed

    # Verify: check /auth/me before MFA verification reports False
    login(api_client, user)
    me_before = api_client.get("/api/v1/auth/me")
    assert me_before.status_code == 200
    assert me_before.data["mfa_verified"] is False

    # Advance time for a new token
    token2 = totp(device.bin_key, drift=1)
    resp = api_client.post(reverse("mfa-verify"), {"code": str(token2).zfill(6)})
    assert resp.status_code == 200
    assert resp.data["mfa_verified"] is True

    # Check /auth/me after MFA verification reports True
    me_after = api_client.get("/api/v1/auth/me")
    assert me_after.status_code == 200
    assert me_after.data["mfa_verified"] is True

@pytest.mark.django_db
def test_wrong_code_throttling(api_client, owner_a):
    user, _ = owner_a
    login(api_client, user)
    resp = api_client.post(reverse("mfa-setup-start"))

    # Try 5 times
    for _ in range(5):
        resp = api_client.post(reverse("mfa-setup-confirm"), {"code": "000000"})
        assert resp.status_code == 400

    # 6th time should be throttled
    resp = api_client.post(reverse("mfa-setup-confirm"), {"code": "000000"})
    assert resp.status_code == 403

@pytest.mark.django_db
def test_recovery_code_verification(api_client, owner_a):
    user, _ = owner_a
    login(api_client, user)
    resp = api_client.post(reverse("mfa-setup-start"))
    device = TOTPDevice.objects.get(user=user, confirmed=False)
    from django_otp.oath import totp
    token = totp(device.bin_key)
    resp = api_client.post(reverse("mfa-setup-confirm"), {"code": str(token).zfill(6)})

    codes = resp.data["recovery_codes"]
    assert len(codes) == 10

    login(api_client, user) # new session
    resp = api_client.post(reverse("mfa-verify"), {"code": codes[0]})
    assert resp.status_code == 200

    # Re-use should fail with 400
    resp = api_client.post(reverse("mfa-verify"), {"code": codes[0]})
    assert resp.status_code == 400

@pytest.mark.django_db
def test_privileged_approval_requires_mfa(api_client, owner_b, tenant_b):
    user, _ = owner_b
    login(api_client, user)

    # Setup Tenant Context
    from common.scoping import SESSION_TENANT_KEY
    session = api_client.session
    session[SESSION_TENANT_KEY] = str(tenant_b.id)
    session.save()

    resp = api_client.post(
        reverse("proposal-decision", kwargs={"proposal_id": "00000000-0000-0000-0000-000000000000"}),
        {"decision": "approve", "expected_version": 1, "proposal_digest": "a" * 64, "reason": "Test"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="dummydummy"
    )
    assert resp.status_code == 403
    assert resp.data["error"]["code"] == "MFA_REQUIRED"
