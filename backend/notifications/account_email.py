"""Queue delivery for the two account email templates."""

import os
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends.locmem import EmailBackend
from django.db import transaction
from django.utils.crypto import constant_time_compare

from accounts.models import Invitation, PasswordResetToken
from jobs import queue
from jobs.registry import register
from notifications.models import EmailOutbox

JOB_KIND = "notifications.account_email"
LOCAL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


def enqueue_account_email(token: Invitation | PasswordResetToken) -> None:
    if isinstance(token, Invitation):
        outbox = EmailOutbox.objects.create(invitation=token)
        tenant, actor = token.tenant, token.invited_by
    elif isinstance(token, PasswordResetToken):
        outbox = EmailOutbox.objects.create(password_reset=token)
        tenant = actor = None
    else:
        raise TypeError("Unsupported account email token")
    queue.enqueue(
        JOB_KIND, {"outbox_id": str(outbox.pk)},
        tenant=tenant, actor=actor, dedupe_key=f"account-email:{outbox.pk}",
    )


def _message(outbox: EmailOutbox) -> EmailMessage | None:
    from accounts.services import _INVITATION_SALT, _PASSWORD_RESET_SALT, account_email_token, hash_token

    if outbox.invitation_id:
        token = outbox.invitation
        if token.is_expired or token.accepted_at is not None:
            return None
        email = token.email
        raw = account_email_token(token, email)
        digest = hash_token(raw, salt=_INVITATION_SALT)
        link = f"{settings.APP_ORIGIN}/invitations/accept#token={raw}"
        subject = "Invitation to join Recall Relay"
        body = (
            f"You have been invited to join {token.tenant.name} on Recall Relay.\n\n"
            f"Your one-time invitation token is:\n{raw}\n\n"
            "This token will expire 48 hours after issuance."
        )
    else:
        token = outbox.password_reset
        if token.is_expired or token.used_at is not None or not token.user.is_active:
            return None
        email = token.user.email
        raw = account_email_token(token, email)
        digest = hash_token(raw, salt=_PASSWORD_RESET_SALT)
        link = f"{settings.APP_ORIGIN}/reset-password#token={raw}"
        subject = "Recall Relay Password Reset"
        body = (
            "A password reset was requested for your account.\n\n"
            f"Your password reset token is:\n{raw}\n\n"
            "This token will expire 1 hour after issuance. "
            "If you did not request this, you can ignore this email."
        )
    # A changed address or signing key must never receive the previously issued credential.
    if not constant_time_compare(token.token_hash, digest):
        return None
    return EmailMessage(subject, f"{body}\n\n{link}\n", to=[email])


def _send_local(message: EmailMessage) -> int:
    if not settings.ACCOUNT_EMAIL_LOCAL_DIRECTORY:
        return EmailBackend().send_messages([message])

    # Publish a complete message to the private local mailbox, never to stdout.
    with NamedTemporaryFile(
        dir=settings.ACCOUNT_EMAIL_LOCAL_DIRECTORY, suffix=".tmp", delete=False
    ) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open("wb") as stream:
            stream.write(message.message().as_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(temporary.with_suffix(".eml"))
    finally:
        temporary.unlink(missing_ok=True)
    return 1


@register(JOB_KIND)
def deliver_account_email(ctx) -> dict:
    try:
        if set(ctx.payload) != {"outbox_id"}:
            raise ValueError
        outbox_id = uuid.UUID(ctx.payload["outbox_id"])
    except (ValueError, TypeError, AttributeError):
        raise queue.PermanentJobError("invalid_account_email_payload") from None

    # Persist uncertainty before crossing the send boundary. Even a process crash or
    # lease takeover after this commit leaves a durable record that blocks any replay.
    with transaction.atomic(durable=True):
        job = queue.lock_current(ctx.lease)
        outbox = EmailOutbox.objects.select_for_update().filter(pk=outbox_id).first()
        if outbox is None:
            raise queue.PermanentJobError("account_email_missing")
        tenant_id = outbox.invitation.tenant_id if outbox.invitation_id else None
        if job.tenant_id != tenant_id:
            raise queue.PermanentJobError("account_email_scope_mismatch")
        if outbox.state != EmailOutbox.State.PENDING:
            return {"delivery_state": outbox.state}
        if settings.EMAIL_BACKEND != LOCAL_BACKEND:
            raise queue.PermanentJobError("account_email_backend_disabled")
        message = _message(outbox)
        outbox.state = EmailOutbox.State.UNCERTAIN if message else EmailOutbox.State.SKIPPED
        outbox.save(update_fields=["state", "updated_at"])

    if message is None:
        return {"delivery_state": outbox.state}

    try:
        accepted = _send_local(message) == 1
    except Exception:
        # Adapter errors may contain recipients or message content. Persist only the state.
        accepted = False

    with ctx.commit() as tx:
        if accepted:
            outbox.state = EmailOutbox.State.ACCEPTED
            outbox.save(update_fields=["state", "updated_at"])
        tx.result = {"delivery_state": outbox.state}
    return tx.result
