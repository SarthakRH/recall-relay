"""MFA factor activation, recovery codes and user-level security events (master guide §7.2; T07).

- Recovery codes are random (80 bits), shown once, and stored only as a keyed HMAC-SHA256 hash.
  A fast keyed hash suits random high-entropy codes and allows an indexed, row-locked lookup.
- Redemption locks the unused row (`SELECT ... FOR UPDATE`), so concurrent requests with the same
  code serialize and exactly one succeeds. Marking it used and the security event commit together.
- Activating a factor (first enrollment or replacement) is one transaction under a lock on the
  user row: confirm the pending device, remove the old factor and its codes, issue new codes and
  record the event. Any failure rolls all of it back, so the old factor keeps working.
"""

import secrets

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import RecoveryCode, SecurityEvent, User

RECOVERY_CODE_COUNT = 10
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O or U.
_CODE_CHARS = 16  # 16 x 5 bits = 80 bits.
_HASH_SALT = "recallrelay.accounts.recovery-code"

# Metadata may hold only these keys, with short scalar values. Codes, secrets and tokens never fit.
_SAFE_METADATA_KEYS = {
    "factor_id",
    "previous_factor_ids",
    "recovery_code_id",
    "codes_issued",
    "codes_remaining",
    "token_id",
    "invitation_id",
    "tenant_id",
}


class UnsafeSecurityMetadata(ValueError):
    pass


def normalize_recovery_code(raw: str) -> str:
    return "".join(ch for ch in str(raw).upper() if ch.isalnum())


def hash_recovery_code(raw: str) -> str:
    """Keyed with SECRET_KEY: a database copy alone cannot be checked against guesses."""
    return salted_hmac(_HASH_SALT, normalize_recovery_code(raw), algorithm="sha256").hexdigest()


def _new_code() -> str:
    chars = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_CHARS))
    return "-".join(chars[i : i + 4] for i in range(0, _CODE_CHARS, 4))


def record_security_event(user, action: str, *, actor=None, metadata=None, request_id: str = ""):
    """Write a user-level security event in the caller's transaction."""
    metadata = dict(metadata or {})
    for key, value in metadata.items():
        if key not in _SAFE_METADATA_KEYS:
            raise UnsafeSecurityMetadata(f"metadata key {key!r} is not allowed in security events")
        values = value if isinstance(value, list) else [value]
        if not all(isinstance(v, (int, str)) and len(str(v)) <= 64 for v in values):
            raise UnsafeSecurityMetadata(f"metadata value for {key!r} must be short identifiers")
    return SecurityEvent.objects.create(
        user=user,
        actor=actor or user,
        action=SecurityEvent.Action(action),
        metadata=metadata,
        request_id=request_id[:64],
    )


def activate_pending_factor(user, code: str, *, request_id: str = ""):
    """Confirm the user's pending TOTP device with `code`. Returns (device, recovery codes) or None.

    A wrong code changes nothing except django-otp's own failure counter, which is committed so its
    throttling still works. A correct code replaces the old factor and codes atomically.
    """
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)  # Serialize enrollments for this user.
        device = (
            TOTPDevice.objects.select_for_update().filter(user=user, confirmed=False).order_by("-id").first()
        )
        if device is None or not device.verify_token(code):
            return None
        previous = list(
            TOTPDevice.objects.filter(user=user, confirmed=True)
            .exclude(pk=device.pk)
            .values_list("pk", flat=True)
        )
        device.confirmed = True
        device.save(update_fields=["confirmed"])
        RecoveryCode.objects.filter(user=user).delete()  # Old codes go with the old factor.
        TOTPDevice.objects.filter(user=user).exclude(pk=device.pk).delete()
        codes = [_new_code() for _ in range(RECOVERY_CODE_COUNT)]
        RecoveryCode.objects.bulk_create(
            [RecoveryCode(user=user, factor=device, code_hash=hash_recovery_code(c)) for c in codes]
        )
        record_security_event(
            user,
            SecurityEvent.Action.MFA_FACTOR_REPLACED if previous else SecurityEvent.Action.MFA_ENROLLED,
            metadata={
                "factor_id": device.pk,
                "previous_factor_ids": previous,
                "codes_issued": len(codes),
            },
            request_id=request_id,
        )
    return device, codes


def redeem_recovery_code(user, raw: str, *, request_id: str = ""):
    """Consume one unused recovery code. Returns the factor it belongs to, or None.

    The unused row is locked, so a concurrent redemption of the same code waits and then finds it
    used. Consumption and its security event commit together or not at all.
    """
    if not normalize_recovery_code(raw):
        return None
    with transaction.atomic():
        code = (
            RecoveryCode.objects.select_for_update(of=("self",))  # Lock the code row, not the factor.
            .filter(
                user=user,
                code_hash=hash_recovery_code(raw),
                used_at__isnull=True,
                factor__confirmed=True,
            )
            .first()
        )
        if code is None:
            return None
        code.used_at = timezone.now()
        code.save(update_fields=["used_at"])
        remaining = RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()
        record_security_event(
            user,
            SecurityEvent.Action.MFA_RECOVERY_CODE_USED,
            metadata={
                "factor_id": code.factor_id,
                "recovery_code_id": str(code.pk),
                "codes_remaining": remaining,
            },
            request_id=request_id,
        )
    return code.factor
