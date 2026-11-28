"""Membership mutations, invitations and password reset flows (master guide §7.2, §7.3; T07).

Role, scope and recent MFA are checked at the service boundary.
Token consumption and its database effects are strictly atomic.
"""

import datetime
import hashlib

from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.exceptions import NotAuthenticated, PermissionDenied, ValidationError

from accounts.mfa import record_security_event
from accounts.models import (
    AttemptLimit,
    Invitation,
    Membership,
    PasswordResetToken,
    Role,
    SecurityEvent,
    User,
    normalize_email_address,
)
from audit.services import record
from common.scoping import TenantContext, get_scoped_or_404, require_role
from notifications.account_email import enqueue_account_email

_INVITATION_SALT = "recallrelay.accounts.invitation"
_PASSWORD_RESET_SALT = "recallrelay.accounts.password_reset"


def hash_token(raw: str, salt: str = _INVITATION_SALT) -> str:
    """Keyed hash using SECRET_KEY: cannot be verified offline against database copies alone."""
    return salted_hmac(salt, raw, algorithm="sha256").hexdigest()


def account_email_token(token: Invitation | PasswordResetToken, email: str) -> str:
    """Derive a credential for this record and address without storing a sendable token."""
    purpose = "invitation" if isinstance(token, Invitation) else "password_reset"
    return salted_hmac(
        f"recallrelay.account_email.v1.{purpose}", f"{token.pk}:{email}", algorithm="sha256"
    ).hexdigest()


@transaction.atomic
def revoke_membership(ctx: TenantContext, membership_id) -> Membership:
    """Revoke another member's access to the actor's selected tenant.

    Enforces owner authority, self-revocation protection, and protection against
    removing the last recoverable owner (master guide §7.2; T07).
    """
    require_role(ctx, Role.OWNER)
    membership = get_scoped_or_404(Membership.objects.select_for_update(), ctx, membership_id)
    if membership.user_id == ctx.user.pk:
        raise PermissionDenied("You cannot revoke your own membership.", code="self_revocation")

    # Protection against removing the last recoverable owner:
    if membership.is_owner and membership.revoked_at is None:
        other_recoverable_owners = (
            Membership.objects.select_for_update()
            .filter(
                tenant=ctx.tenant,
                is_owner=True,
                revoked_at__isnull=True,
                user__is_active=True,
            )
            .exclude(pk=membership.pk)
        )
        if not other_recoverable_owners.exists():
            raise PermissionDenied("Cannot revoke the last recoverable owner.", code="last_owner")

    if membership.revoked_at is None:
        membership.revoked_at = timezone.now()
        membership.revoked_by = ctx.user
        membership.save(update_fields=["revoked_at", "revoked_by", "updated_at"])
        record(ctx, "membership.revoked", membership, metadata={"roles": membership.roles})
    return membership


@transaction.atomic
def create_invitation(
    ctx: TenantContext, email: str, roles: list[str], *, request_id: str = ""
) -> tuple[Invitation, str]:
    """Create a single-use, expiring workspace invitation (master guide §7.2, §7.3).

    Requires tenant owner permission. Queues an account invitation email in the local outbox.
    Secrets and plaintext tokens are never logged.
    """
    require_role(ctx, Role.OWNER)

    valid_roles = {Role.OPERATOR.value, Role.REVIEWER.value, Role.OWNER.value}
    if not isinstance(roles, list) or not roles or any(r not in valid_roles for r in roles):
        raise ValidationError(
            {
                "roles": (
                    "Roles must be a non-empty subset of allowed workspace roles "
                    "(operator, reviewer, owner)."
                )
            }
        )

    norm_email = normalize_email_address(email)
    if not norm_email or "@" not in norm_email:
        raise ValidationError({"email": "Enter a valid email address."})

    # Check if an active member already has this email in this tenant
    if Membership.objects.filter(tenant=ctx.tenant, user__email=norm_email, revoked_at__isnull=True).exists():
        raise ValidationError({"email": "A member with this email already exists in this workspace."})

    expires_at = timezone.now() + datetime.timedelta(hours=48)

    invitation = Invitation(
        tenant=ctx.tenant,
        email=norm_email,
        roles=roles,
        invited_by=ctx.user,
        expires_at=expires_at,
    )

    raw_token = account_email_token(invitation, norm_email)
    invitation.token_hash = hash_token(raw_token, salt=_INVITATION_SALT)
    invitation.save(force_insert=True)

    record(
        ctx,
        "invitation.created",
        invitation,
        metadata={"email": norm_email, "roles": roles},
        request_id=request_id,
    )

    enqueue_account_email(invitation)

    return invitation, raw_token


@transaction.atomic
def accept_invitation(
    token: str,
    password: str | None = None,
    *,
    actor: User | None = None,
    request_id: str = "",
) -> tuple[User, Membership]:
    """Accept an invitation token, validate the password, and create/update workspace membership.

    For new accounts: validates password and creates user atomically.
    For existing accounts: requires authentication as that invited user under normal login/MFA policy,
    and preserves existing password, enrolled factors, and unrelated memberships.
    Consumption and database effects are strictly atomic.
    """
    if not token or not isinstance(token, str):
        raise ValidationError({"token": "Invitation token is required."})

    token_h = hash_token(token.strip(), salt=_INVITATION_SALT)
    invitation = Invitation.objects.select_for_update().filter(token_hash=token_h).first()
    if invitation is None:
        raise ValidationError({"token": "Invalid or expired invitation token."})
    if invitation.accepted_at is not None:
        raise ValidationError({"token": "This invitation has already been accepted."})
    if invitation.is_expired:
        raise ValidationError({"token": "This invitation has expired."})

    user = User.objects.filter(email=invitation.email).first()
    if user is not None:
        if not user.is_active:
            raise PermissionDenied("Account is inactive.", code="inactive_account")
        if actor is None or not actor.is_authenticated:
            raise NotAuthenticated("Authentication required to accept invitation for an existing account.")
        if actor.pk != user.pk:
            raise PermissionDenied(
                "You must be signed in as the invited user to accept this invitation.",
                code="mismatched_user",
            )
        if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
            if not getattr(actor, "is_verified", lambda: False)():
                raise PermissionDenied(
                    "MFA verification required to accept this invitation.",
                    code="mfa_required",
                )
    else:
        if not password:
            raise ValidationError({"password": ["Password is required for new accounts."]})
        try:
            validate_password(password, user=User(email=invitation.email))
        except DjangoValidationError as e:
            raise ValidationError({"password": list(e.messages)}) from e
        user = User.objects.create_user(email=invitation.email, password=password)

    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["accepted_at"])

    is_operator = Role.OPERATOR.value in invitation.roles
    is_reviewer = Role.REVIEWER.value in invitation.roles
    is_owner = Role.OWNER.value in invitation.roles

    membership, created = Membership.objects.select_for_update().get_or_create(
        tenant=invitation.tenant,
        user=user,
        defaults={
            "is_operator": is_operator,
            "is_reviewer": is_reviewer,
            "is_owner": is_owner,
        },
    )
    if not created:
        membership.is_operator = is_operator or membership.is_operator
        membership.is_reviewer = is_reviewer or membership.is_reviewer
        membership.is_owner = is_owner or membership.is_owner
        membership.revoked_at = None
        membership.revoked_by = None
        membership.save(
            update_fields=["is_operator", "is_reviewer", "is_owner", "revoked_at", "revoked_by", "updated_at"]
        )

    record_security_event(
        user,
        SecurityEvent.Action.INVITATION_ACCEPTED,
        metadata={
            "invitation_id": str(invitation.id),
            "tenant_id": str(invitation.tenant_id),
        },
        request_id=request_id,
    )

    return user, membership


def request_password_reset(email: str, *, request_id: str = "") -> dict:
    """Request a password reset email.

    Always returns a generic response to prevent account enumeration.
    Enforces bounded rate limiting via AttemptLimit.
    """
    norm_email = normalize_email_address(email or "")
    if norm_email:
        digest = hashlib.sha256(norm_email.encode()).hexdigest()
        key = f"password_reset:{digest}"
        if not AttemptLimit.admit(key, max_attempts=5, window_seconds=900):
            raise PermissionDenied(
                "Too many password reset attempts. Please try again later.",
                code="too_many_attempts",
            )

        user = User.objects.filter(email=norm_email, is_active=True).first()
        if user is not None:
            with transaction.atomic():
                token = PasswordResetToken(
                    user=user,
                    expires_at=timezone.now() + datetime.timedelta(hours=1),
                )
                raw_token = account_email_token(token, user.email)
                token.token_hash = hash_token(raw_token, salt=_PASSWORD_RESET_SALT)
                token.save(force_insert=True)
                enqueue_account_email(token)

    return {"message": "If an account exists with this email address, a password reset link has been sent."}


@transaction.atomic
def confirm_password_reset(token: str, new_password: str, *, request_id: str = "") -> User:
    """Consume a password reset token, validate new password, and update user credentials.

    - Token consumption and database effects are atomic.
    - Preserves enrolled MFA factors (TOTPDevice and RecoveryCode).
    - Does not grant a verified MFA session.
    - Invalidates existing authenticated sessions by changing password hash and deleting active sessions.
    """
    if not token or not isinstance(token, str):
        raise ValidationError({"token": "Password reset token is required."})

    token_h = hash_token(token.strip(), salt=_PASSWORD_RESET_SALT)
    reset_token = PasswordResetToken.objects.select_for_update().filter(token_hash=token_h).first()
    if reset_token is None:
        raise ValidationError({"token": "Invalid or expired password reset token."})
    if reset_token.used_at is not None:
        raise ValidationError({"token": "This password reset token has already been used."})
    if reset_token.is_expired:
        raise ValidationError({"token": "This password reset token has expired."})

    user = User.objects.select_for_update().get(pk=reset_token.user_id)
    if not user.is_active:
        raise ValidationError({"email": "User account is inactive."})

    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as e:
        raise ValidationError({"password": list(e.messages)}) from e

    user.set_password(new_password)
    user.save(update_fields=["password"])

    reset_token.used_at = timezone.now()
    reset_token.save(update_fields=["used_at"])

    record_security_event(
        user,
        SecurityEvent.Action.PASSWORD_RESET,
        metadata={"token_id": str(reset_token.id)},
        request_id=request_id,
    )

    # Invalidate existing authenticated sessions:
    # 1. Changing user.password changes user.get_session_auth_hash(), causing
    #    AuthenticationMiddleware to reject any existing sessions for this user.
    # 2. Explicitly flush active Session rows for this user from database session store:
    for session_row in Session.objects.filter(expire_date__gte=timezone.now()):
        try:
            data = session_row.get_decoded()
            if data.get("_auth_user_id") == str(user.pk):
                session_row.delete()
        except Exception:
            pass

    return user
