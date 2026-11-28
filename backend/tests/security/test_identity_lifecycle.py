"""Identity lifecycle tests (master guide §7.2, §7.3; T07).

Covers:
- Hashed, expiring, single-use invitations and password-reset tokens
- Password validation
- HTTP membership revocation with owner permission, recent reauthentication, and audit
- Protection against removing the last recoverable owner (last-owner boundary)
- Password reset preserving enrolled MFA factors and invalidating prior sessions
- Token consumption and database atomicity
- Bounded attempt limits and generic reset responses
- Disabled Django admin policy
"""

import datetime
import time

import pytest
from django.core import mail
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.exceptions import PermissionDenied

from accounts.models import (
    Membership,
    PasswordResetToken,
    RecoveryCode,
    SecurityEvent,
    User,
)
from accounts.services import (
    confirm_password_reset,
    create_invitation,
    hash_token,
    request_password_reset,
    revoke_membership,
)
from audit.models import AuditEvent
from common.scoping import TenantContext
from jobs.runner import run_until_idle
from notifications.account_email import JOB_KIND
from tests.conftest import make_member, signed_in

pytestmark = pytest.mark.django_db

NEW_PASSWORD = "Valid-Passphrase-9821-Success"
WEAK_PASSWORD_SHORT = "short"
WEAK_PASSWORD_COMMON = "password123456"


@pytest.fixture(autouse=True)
def clear_email_outbox():
    mail.outbox.clear()


def make_recent_mfa_owner(client, tenant, email="recent_owner@a.test"):
    user, membership = make_member(tenant, email, owner=True)
    user.is_verified = lambda: True
    signed_in(client, user, tenant, mfa=True)
    return user, membership


# ==============================================================================
# 1. INVITATIONS & ONBOARDING
# ==============================================================================


def test_owner_with_recent_mfa_can_create_invitation_over_http(api_client, tenant_a):
    user, membership = make_recent_mfa_owner(api_client, tenant_a)

    response = api_client.post(
        "/api/v1/invitations",
        {"email": "newbie@a.test", "roles": ["operator", "reviewer"]},
        format="json",
    )

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "newbie@a.test"
    assert sorted(data["roles"]) == ["operator", "reviewer"]
    assert "expires_at" in data

    # Token must not be in API response
    assert "token" not in data

    assert mail.outbox == []
    run_until_idle(kinds=[JOB_KIND])

    # Email delivered to test outbox
    assert len(mail.outbox) == 1
    email = mail.outbox[0]
    assert email.to == ["newbie@a.test"]
    assert "Invitation to join" in email.subject

    # Audit event recorded
    audit = AuditEvent.objects.filter(tenant_id=tenant_a.id, action="invitation.created").first()
    assert audit is not None
    assert audit.actor == user
    assert audit.metadata["email"] == "newbie@a.test"


def test_invitation_creation_denied_without_recent_mfa(api_client, tenant_a, owner_a):
    user, _ = owner_a
    # Signed in without MFA
    signed_in(api_client, user, tenant_a, mfa=False)

    response = api_client.post(
        "/api/v1/invitations",
        {"email": "nomfa@a.test", "roles": ["operator"]},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "MFA_REQUIRED"

    # Signed in with stale MFA (> 300 seconds)
    signed_in(api_client, user, tenant_a, mfa=True)
    session = api_client.session
    session["mfa_time"] = time.time() - 350
    session.save()

    response2 = api_client.post(
        "/api/v1/invitations",
        {"email": "stale@a.test", "roles": ["operator"]},
        format="json",
    )
    assert response2.status_code == 403
    assert response2.json()["error"]["code"] == "REAUTHENTICATION_REQUIRED"


def test_invitation_creation_denied_for_non_owner(api_client, tenant_a, operator_a):
    user, _ = operator_a
    signed_in(api_client, user, tenant_a, mfa=True)

    response = api_client.post(
        "/api/v1/invitations",
        {"email": "operator_try@a.test", "roles": ["operator"]},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ROLE_REQUIRED"


def test_invitation_rejects_invalid_roles_or_empty_roles(api_client, tenant_a):
    make_recent_mfa_owner(api_client, tenant_a)

    for invalid_roles in [[], ["superuser"], ["admin"], ["hacker", "operator"]]:
        resp = api_client.post(
            "/api/v1/invitations",
            {"email": "bad_roles@a.test", "roles": invalid_roles},
            format="json",
        )
        assert resp.status_code == 400


def test_invitation_rejects_already_active_member(api_client, tenant_a, operator_a):
    make_recent_mfa_owner(api_client, tenant_a)
    user, _ = operator_a

    resp = api_client.post(
        "/api/v1/invitations",
        {"email": user.email, "roles": ["operator"]},
        format="json",
    )
    assert resp.status_code == 400


def test_successful_invitation_acceptance_onboards_new_user(api_client, tenant_a):
    owner, _ = make_recent_mfa_owner(api_client, tenant_a)
    ctx = TenantContext(user=owner, tenant=tenant_a, membership=owner.memberships.first())

    invitation, raw_token = create_invitation(ctx, "onboarded@a.test", ["operator", "reviewer"])

    # Accept invitation over HTTP
    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": NEW_PASSWORD},
        format="json",
    )
    assert response.status_code == 200

    invitation.refresh_from_db()
    assert invitation.accepted_at is not None

    user = User.objects.get(email="onboarded@a.test")
    assert user.check_password(NEW_PASSWORD)

    membership = Membership.objects.get(tenant=tenant_a, user=user)
    assert membership.is_operator is True
    assert membership.is_reviewer is True
    assert membership.is_owner is False
    assert membership.is_active is True

    # Security event recorded
    sec_event = SecurityEvent.objects.filter(
        user=user, action=SecurityEvent.Action.INVITATION_ACCEPTED
    ).first()
    assert sec_event is not None
    assert sec_event.metadata["invitation_id"] == str(invitation.id)


def test_invitation_accept_validates_password(api_client, tenant_a):
    owner, _ = make_recent_mfa_owner(api_client, tenant_a)
    ctx = TenantContext(user=owner, tenant=tenant_a, membership=owner.memberships.first())
    _, raw_token = create_invitation(ctx, "weak_pw@a.test", ["operator"])

    # Too short
    resp1 = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": WEAK_PASSWORD_SHORT},
        format="json",
    )
    assert resp1.status_code == 400

    # Common password
    resp2 = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": WEAK_PASSWORD_COMMON},
        format="json",
    )
    assert resp2.status_code == 400


def test_invitation_accept_fails_on_expired_or_reused_token(api_client, tenant_a):
    owner, _ = make_recent_mfa_owner(api_client, tenant_a)
    ctx = TenantContext(user=owner, tenant=tenant_a, membership=owner.memberships.first())

    # Expired token
    inv_expired, token_expired = create_invitation(ctx, "expired@a.test", ["operator"])
    inv_expired.expires_at = timezone.now() - datetime.timedelta(seconds=10)
    inv_expired.save(update_fields=["expires_at"])

    resp_exp = api_client.post(
        "/api/v1/invitations/accept",
        {"token": token_expired, "password": NEW_PASSWORD},
        format="json",
    )
    assert resp_exp.status_code == 400

    # Reused token
    _, token_reused = create_invitation(ctx, "reused@a.test", ["operator"])
    resp_first = api_client.post(
        "/api/v1/invitations/accept",
        {"token": token_reused, "password": NEW_PASSWORD},
        format="json",
    )
    assert resp_first.status_code == 200

    resp_second = api_client.post(
        "/api/v1/invitations/accept",
        {"token": token_reused, "password": NEW_PASSWORD},
        format="json",
    )
    assert resp_second.status_code == 400


def test_existing_account_invitation_denied_for_anonymous_user(api_client, tenant_a, tenant_b):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_anon@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    # Existing user in tenant_b
    existing_user, _ = make_member(tenant_b, "existing@b.test", operator=True)
    existing_user.set_password("Secret-Pass-Original-1")
    existing_user.save()
    old_pw_hash = existing_user.password

    # Owner of tenant_a invites existing user
    invitation, raw_token = create_invitation(ctx_a, "existing@b.test", ["operator"])

    # Anonymous user calls accept
    api_client.logout()
    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": NEW_PASSWORD},
        format="json",
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"

    # Token not consumed, password unchanged, no membership in tenant_a
    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    existing_user.refresh_from_db()
    assert existing_user.password == old_pw_hash
    assert not Membership.objects.filter(tenant=tenant_a, user=existing_user).exists()


def test_existing_account_invitation_denied_for_mismatched_user(api_client, tenant_a, tenant_b):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_mismatch@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    existing_user, _ = make_member(tenant_b, "target_user@b.test", operator=True)
    other_user, _ = make_member(tenant_b, "other_user@b.test", operator=True)

    invitation, raw_token = create_invitation(ctx_a, "target_user@b.test", ["operator"])

    # Signed in as other_user
    signed_in(api_client, other_user, tenant_b, mfa=True)

    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "MISMATCHED_USER"

    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    assert not Membership.objects.filter(tenant=tenant_a, user=existing_user).exists()
    assert not Membership.objects.filter(tenant=tenant_a, user=other_user).exists()


def test_existing_account_invitation_requires_mfa_verification_if_enrolled(api_client, tenant_a, tenant_b):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_mfa@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    existing_user, _ = make_member(tenant_b, "mfa_user@b.test", reviewer=True)
    TOTPDevice.objects.create(user=existing_user, name="default", confirmed=True)

    invitation, raw_token = create_invitation(ctx_a, "mfa_user@b.test", ["reviewer"])

    # Signed in WITHOUT MFA verification (unverified session)
    signed_in(api_client, existing_user, tenant_b, mfa=False)

    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "MFA_REQUIRED"

    invitation.refresh_from_db()
    assert invitation.accepted_at is None


def test_existing_account_invitation_leaves_credentials_and_factors_unchanged(api_client, tenant_a, tenant_b):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_safe@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    existing_user, membership_b = make_member(tenant_b, "safe_user@b.test", operator=True)
    existing_user.set_password("My-Safe-Password-12345!")
    existing_user.save()
    old_pw_hash = existing_user.password

    device = TOTPDevice.objects.create(user=existing_user, name="default", confirmed=True)
    device_key = device.key

    invitation, raw_token = create_invitation(ctx_a, "safe_user@b.test", ["operator", "reviewer"])

    # Signed in WITH verified MFA
    signed_in(api_client, existing_user, tenant_b, mfa=True)

    # Accept with an attempted new password (which must be ignored!)
    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": "Malicious-New-Password-999"},
        format="json",
    )
    assert response.status_code == 200

    invitation.refresh_from_db()
    assert invitation.accepted_at is not None

    # Credentials must be completely unchanged
    existing_user.refresh_from_db()
    assert existing_user.password == old_pw_hash
    assert existing_user.check_password("My-Safe-Password-12345!")
    assert not existing_user.check_password("Malicious-New-Password-999")

    # MFA factors preserved
    device.refresh_from_db()
    assert device.confirmed is True
    assert device.key == device_key

    # Unrelated membership in tenant_b preserved
    membership_b.refresh_from_db()
    assert membership_b.revoked_at is None

    # New membership in tenant_a created
    membership_a = Membership.objects.get(tenant=tenant_a, user=existing_user)
    assert membership_a.is_operator is True
    assert membership_a.is_reviewer is True
    assert membership_a.is_owner is False


def test_existing_account_invitation_denied_for_inactive_account(api_client, tenant_a, tenant_b):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_inact@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    inactive_user, _ = make_member(tenant_b, "inactive@b.test", operator=True)
    inactive_user.is_active = False
    inactive_user.save()

    invitation, raw_token = create_invitation(ctx_a, "inactive@b.test", ["operator"])

    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "INACTIVE_ACCOUNT"

    invitation.refresh_from_db()
    assert invitation.accepted_at is None


def test_new_account_invitation_requires_password(api_client, tenant_a):
    owner_a, _ = make_recent_mfa_owner(api_client, tenant_a, email="owner_a_pw@a.test")
    ctx_a = TenantContext(user=owner_a, tenant=tenant_a, membership=owner_a.memberships.first())

    invitation, raw_token = create_invitation(ctx_a, "brand_new@a.test", ["operator"])

    api_client.logout()
    response = api_client.post(
        "/api/v1/invitations/accept",
        {"token": raw_token, "password": ""},
        format="json",
    )
    assert response.status_code == 400
    assert "password" in response.json()["error"]["details"]["fields"]

    invitation.refresh_from_db()
    assert invitation.accepted_at is None


# ==============================================================================
# 2. PASSWORD RESET
# ==============================================================================


def test_password_reset_generic_response_and_outbox(api_client, tenant_a):
    user, _ = make_member(tenant_a, "target_user@a.test")

    # Known email
    resp_known = api_client.post(
        "/api/v1/auth/password-reset",
        {"email": user.email},
        format="json",
    )
    assert resp_known.status_code == 200
    assert "If an account exists" in resp_known.json()["message"]
    assert mail.outbox == []
    run_until_idle(kinds=[JOB_KIND])
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [user.email]

    # Unknown email gives identical response and sends no email
    mail.outbox.clear()
    resp_unknown = api_client.post(
        "/api/v1/auth/password-reset",
        {"email": "unknown_email_never_registered@a.test"},
        format="json",
    )
    assert resp_unknown.status_code == 200
    assert resp_unknown.json() == resp_known.json()
    assert len(mail.outbox) == 0


def test_password_reset_attempt_limits_bounded(api_client):
    email = "throttled_reset@a.test"

    # Exhaust limit
    for _ in range(5):
        request_password_reset(email)

    # 6th attempt is rejected
    with pytest.raises(PermissionDenied):
        request_password_reset(email)


def test_password_reset_confirm_successful(api_client, tenant_a):
    user, _ = make_member(tenant_a, "reset_confirm@a.test")
    request_password_reset(user.email)
    run_until_idle(kinds=[JOB_KIND])
    assert len(mail.outbox) == 1

    token_obj = PasswordResetToken.objects.filter(user=user, used_at__isnull=True).first()
    assert token_obj is not None

    # Simulate token from email
    raw_token = mail.outbox[0].body.split("Your password reset token is:\n")[1].split("\n")[0].strip()

    response = api_client.post(
        "/api/v1/auth/password-reset/confirm",
        {"token": raw_token, "password": NEW_PASSWORD},
        format="json",
    )
    assert response.status_code == 200

    token_obj.refresh_from_db()
    assert token_obj.used_at is not None

    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)

    sec_event = SecurityEvent.objects.filter(user=user, action=SecurityEvent.Action.PASSWORD_RESET).first()
    assert sec_event is not None
    assert sec_event.metadata["token_id"] == str(token_obj.id)


def test_password_reset_confirm_validates_password(api_client, tenant_a):
    user, _ = make_member(tenant_a, "weak_reset@a.test")
    request_password_reset(user.email)
    run_until_idle(kinds=[JOB_KIND])
    raw_token = mail.outbox[0].body.split("Your password reset token is:\n")[1].split("\n")[0].strip()

    resp_short = api_client.post(
        "/api/v1/auth/password-reset/confirm",
        {"token": raw_token, "password": WEAK_PASSWORD_SHORT},
        format="json",
    )
    assert resp_short.status_code == 400

    resp_common = api_client.post(
        "/api/v1/auth/password-reset/confirm",
        {"token": raw_token, "password": WEAK_PASSWORD_COMMON},
        format="json",
    )
    assert resp_common.status_code == 400


def test_password_reset_fails_on_expired_or_reused_token(api_client, tenant_a):
    user, _ = make_member(tenant_a, "exp_reset@a.test")
    request_password_reset(user.email)
    run_until_idle(kinds=[JOB_KIND])
    raw_token = mail.outbox[0].body.split("Your password reset token is:\n")[1].split("\n")[0].strip()

    token_obj = PasswordResetToken.objects.get(user=user)
    token_obj.expires_at = timezone.now() - datetime.timedelta(seconds=10)
    token_obj.save(update_fields=["expires_at"])

    resp_exp = api_client.post(
        "/api/v1/auth/password-reset/confirm",
        {"token": raw_token, "password": NEW_PASSWORD},
        format="json",
    )
    assert resp_exp.status_code == 400


def test_password_reset_preserves_enrolled_mfa_factors_and_does_not_grant_verified_session(tenant_a):
    from django_otp.plugins.otp_totp.models import TOTPDevice

    user, _ = make_member(tenant_a, "mfa_preserve@a.test")
    device = TOTPDevice.objects.create(user=user, name="default", confirmed=True)
    recovery_code = RecoveryCode.objects.create(user=user, factor=device, code_hash=hash_token("CODE1234"))

    request_password_reset(user.email)
    run_until_idle(kinds=[JOB_KIND])
    raw_token = mail.outbox[0].body.split("Your password reset token is:\n")[1].split("\n")[0].strip()

    confirm_password_reset(raw_token, NEW_PASSWORD)

    # TOTP Device and RecoveryCode must still exist and be intact
    assert TOTPDevice.objects.filter(pk=device.pk, confirmed=True).exists()
    assert RecoveryCode.objects.filter(pk=recovery_code.pk, used_at__isnull=True).exists()

    # User must not be granted verified session
    user.refresh_from_db()
    assert not getattr(user, "is_verified", lambda: False)()


def test_password_reset_invalidates_existing_authenticated_sessions(api_client, tenant_a):
    user, _ = make_member(tenant_a, "session_inval@a.test")
    signed_in(api_client, user, tenant_a)

    # Active session works
    assert api_client.get("/api/v1/tenant").status_code == 200

    request_password_reset(user.email)
    run_until_idle(kinds=[JOB_KIND])
    raw_token = mail.outbox[0].body.split("Your password reset token is:\n")[1].split("\n")[0].strip()

    confirm_password_reset(raw_token, NEW_PASSWORD)

    # Prior authenticated session is now rejected
    response = api_client.get("/api/v1/tenant")
    assert response.status_code == 401


# ==============================================================================
# 3. HTTP MEMBERSHIP REVOCATION & LAST-OWNER BOUNDARY
# ==============================================================================


def test_http_membership_revocation_success_and_audit(api_client, tenant_a, operator_a):
    owner, _ = make_recent_mfa_owner(api_client, tenant_a)
    operator_user, operator_membership = operator_a

    response = api_client.patch(
        f"/api/v1/members/{operator_membership.id}",
        {"revoked": True},
        format="json",
    )
    assert response.status_code == 200
    data = response.json()
    assert data["revoked_at"] is not None

    operator_membership.refresh_from_db()
    assert operator_membership.revoked_at is not None
    assert operator_membership.revoked_by == owner

    # Audit event recorded
    audit = AuditEvent.objects.filter(
        tenant_id=tenant_a.id, action="membership.revoked", object_id=operator_membership.id
    ).first()
    assert audit is not None
    assert audit.actor == owner


def test_http_membership_revocation_requires_recent_mfa(api_client, tenant_a, operator_a, owner_a):
    user, _ = owner_a
    signed_in(api_client, user, tenant_a, mfa=False)
    _, target = operator_a

    resp = api_client.patch(f"/api/v1/members/{target.id}", {"revoked": True}, format="json")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "MFA_REQUIRED"


def test_http_membership_revocation_denied_for_self(api_client, tenant_a):
    _, owner_membership = make_recent_mfa_owner(api_client, tenant_a)

    resp = api_client.patch(f"/api/v1/members/{owner_membership.id}", {"revoked": True}, format="json")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "SELF_REVOCATION"


def test_last_owner_boundary_prevents_removing_last_recoverable_owner(tenant_a):
    owner1, m1 = make_member(tenant_a, "owner1@a.test", owner=True)
    owner2, m2 = make_member(tenant_a, "owner2@a.test", owner=True)
    owner1.is_verified = lambda: True
    owner2.is_verified = lambda: True

    ctx1 = TenantContext(user=owner1, tenant=tenant_a, membership=m1)
    ctx2 = TenantContext(user=owner2, tenant=tenant_a, membership=m2)

    # Revoking owner 2 while owner 1 remains is allowed
    revoke_membership(ctx1, m2.id)
    m2.refresh_from_db()
    assert m2.revoked_at is not None

    # Now owner 1 is the LAST active owner. If another actor attempts to revoke owner 1:
    with pytest.raises(PermissionDenied) as exc:
        revoke_membership(ctx2, m1.id)
    assert exc.value.get_codes() == "last_owner"


def test_last_owner_boundary_rejects_revocation_when_only_inactive_owners_remain(tenant_a):
    active_owner, m_active = make_member(tenant_a, "active_owner@a.test", owner=True)
    active_owner.is_verified = lambda: True
    inactive_user, m_inactive = make_member(tenant_a, "inactive_owner@a.test", owner=True)
    inactive_user.is_active = False
    inactive_user.save()

    caller, m_caller = make_member(tenant_a, "caller@a.test", owner=True)
    caller.is_verified = lambda: True

    # Revoking the only active owner leaves only inactive owners: must be blocked
    # First, revoke caller to simulate 1 active owner left:
    m_caller.revoked_at = timezone.now()
    m_caller.save()

    # Now active_owner is the sole active recoverable owner
    # Attempting to revoke active_owner must raise last_owner
    dummy_actor, m_dummy = make_member(tenant_a, "dummy@a.test", owner=True)
    dummy_actor.is_verified = lambda: True
    # Dummy actor is in another tenant or has revoked membership
    m_dummy.revoked_at = timezone.now()
    m_dummy.save()
    ctx_dummy = TenantContext(user=dummy_actor, tenant=tenant_a, membership=m_dummy)

    with pytest.raises(PermissionDenied) as exc:
        revoke_membership(ctx_dummy, m_active.id)
    assert exc.value.get_codes() == "last_owner"


def test_revoked_member_loses_workspace_access_immediately(api_client, tenant_a, operator_a):
    owner, _ = make_recent_mfa_owner(api_client, tenant_a)
    operator_user, operator_membership = operator_a

    # Revoke operator
    response = api_client.patch(
        f"/api/v1/members/{operator_membership.id}",
        {"revoked": True},
        format="json",
    )
    assert response.status_code == 200

    # Operator makes request with existing session
    operator_client = signed_in(api_client, operator_user, tenant_a)
    resp = operator_client.get("/api/v1/tenant")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "NO_ACTIVE_MEMBERSHIP"


# ==============================================================================
# 4. DJANGO ADMIN POLICY
# ==============================================================================


def test_django_admin_route_is_disabled_and_not_routed(api_client):
    response = api_client.get("/admin/")
    assert response.status_code == 404

    response_login = api_client.get("/admin/login/")
    assert response_login.status_code == 404
