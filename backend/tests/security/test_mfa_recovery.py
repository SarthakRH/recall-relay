"""T07: hashed single-use recovery codes, atomic factor replacement, user-level security events."""

import json
import threading

import pytest
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts import mfa
from accounts.models import RecoveryCode, SecurityEvent
from audit.models import AuditEvent
from common.models import ImmutableRowError
from tests.security.test_mfa import login


def token_for(device) -> str:
    return str(totp(device.bin_key)).zfill(6)


def enroll(user):
    """Enroll through the service: a pending device confirmed with its current code."""
    pending = TOTPDevice.objects.create(user=user, name="default", confirmed=False)
    device, codes = mfa.activate_pending_factor(user, token_for(pending))
    return device, codes


def stored_text() -> str:
    """Every stored column of the tables that could ever hold a code, as one string."""
    rows = {
        "recovery": list(RecoveryCode.objects.values()),
        "security_events": list(SecurityEvent.objects.values()),
        "audit": list(AuditEvent.objects.values()),
    }
    return json.dumps(rows, default=str)


def unused(user) -> int:
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


@pytest.mark.django_db
def test_enrollment_stores_only_hashes_and_records_a_user_level_event(api_client, owner_a):
    user, _ = owner_a
    login(api_client, user)
    assert api_client.post(reverse("mfa-setup-start")).status_code == 200
    submitted = token_for(TOTPDevice.objects.get(user=user, confirmed=False))
    response = api_client.post(reverse("mfa-setup-confirm"), {"code": submitted})

    assert response.status_code == 200
    codes = response.data["recovery_codes"]
    assert len(codes) == len(set(codes)) == 10
    stored = set(RecoveryCode.objects.filter(user=user).values_list("code_hash", flat=True))
    assert stored == {mfa.hash_recovery_code(c) for c in codes}
    text = stored_text()
    for raw in codes:
        assert raw not in text and mfa.normalize_recovery_code(raw) not in text
    assert submitted not in json.dumps(list(SecurityEvent.objects.values("metadata")))

    event = SecurityEvent.objects.get(user=user)
    device = TOTPDevice.objects.get(user=user, confirmed=True)
    assert event.action == "mfa.enrolled" and event.actor == user
    assert event.metadata == {"factor_id": device.pk, "previous_factor_ids": [], "codes_issued": 10}
    assert not hasattr(event, "tenant_id")  # User-level: no tenant is required or invented.
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_recovery_code_works_once_and_each_use_is_recorded(api_client, owner_a):
    user, _ = owner_a
    _, codes = enroll(user)

    login(api_client, user)
    first = api_client.post(reverse("mfa-verify"), {"code": codes[0]})
    assert first.status_code == 200 and first.data["mfa_verified"] is True
    login(api_client, user)
    assert api_client.post(reverse("mfa-verify"), {"code": codes[0]}).status_code == 400  # Used.
    loose = codes[1].lower().replace("-", "")  # Case and separators are not significant.
    assert api_client.post(reverse("mfa-verify"), {"code": loose}).status_code == 200

    events = SecurityEvent.objects.filter(user=user, action="mfa.recovery_code_used").order_by("id")
    assert [e.metadata["codes_remaining"] for e in events] == [9, 8]
    assert unused(user) == 8
    text = stored_text()
    assert all(raw not in text for raw in codes)


@pytest.mark.django_db(transaction=True)
def test_concurrent_redemptions_of_one_code_let_exactly_one_succeed(owner_a):
    user, _ = owner_a
    _, codes = enroll(user)
    contenders = 8
    barrier = threading.Barrier(contenders)
    results = [None] * contenders

    def redeem(index):
        try:
            barrier.wait(timeout=10)
            results[index] = mfa.redeem_recovery_code(user, codes[0]) is not None
        except Exception as exc:  # Surface anything unexpected in the assertion.
            results[index] = f"error: {exc!r}"
        finally:
            connection.close()

    threads = [threading.Thread(target=redeem, args=(i,)) for i in range(contenders)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(results, key=str) == [False] * (contenders - 1) + [True]
    assert SecurityEvent.objects.filter(user=user, action="mfa.recovery_code_used").count() == 1
    assert unused(user) == 9


@pytest.mark.django_db
def test_a_failed_security_event_write_rolls_back_the_redemption(owner_a, monkeypatch):
    user, _ = owner_a
    _, codes = enroll(user)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic security event failure")

    with monkeypatch.context() as patch:
        patch.setattr(mfa, "record_security_event", broken)
        with pytest.raises(RuntimeError, match="security event"):
            mfa.redeem_recovery_code(user, codes[0])
    assert unused(user) == 10  # The code was not consumed.
    assert not SecurityEvent.objects.filter(action="mfa.recovery_code_used").exists()
    assert mfa.redeem_recovery_code(user, codes[0]) is not None  # Still usable once.


@pytest.mark.django_db
def test_a_failed_replacement_confirmation_keeps_the_working_factor_and_codes(owner_a):
    user, _ = owner_a
    old_factor, codes = enroll(user)
    pending = TOTPDevice.objects.create(user=user, name="replacement", confirmed=False)

    wrong = str((int(token_for(pending)) + 1) % 1_000_000).zfill(6)
    assert mfa.activate_pending_factor(user, wrong) is None

    assert TOTPDevice.objects.get(pk=old_factor.pk).confirmed
    assert unused(user) == 10
    pending.refresh_from_db()
    assert not pending.confirmed and pending.throttling_failure_count == 1  # Throttle still counts.
    assert mfa.redeem_recovery_code(user, codes[0]) == old_factor


@pytest.mark.parametrize("failure", ["security_event", "new_codes"])
@pytest.mark.django_db
def test_a_failed_write_during_replacement_rolls_everything_back(owner_a, monkeypatch, failure):
    user, _ = owner_a
    old_factor, codes = enroll(user)
    old_hashes = set(RecoveryCode.objects.filter(user=user).values_list("code_hash", flat=True))
    pending = TOTPDevice.objects.create(user=user, name="replacement", confirmed=False)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic replacement failure")

    with monkeypatch.context() as patch:
        if failure == "security_event":
            patch.setattr(mfa, "record_security_event", broken)
        else:
            patch.setattr(RecoveryCode.objects, "bulk_create", broken)
        with pytest.raises(RuntimeError, match="replacement failure"):
            mfa.activate_pending_factor(user, token_for(pending))

    assert TOTPDevice.objects.get(pk=old_factor.pk).confirmed  # The old factor survives.
    assert not TOTPDevice.objects.get(pk=pending.pk).confirmed
    assert set(RecoveryCode.objects.filter(user=user).values_list("code_hash", flat=True)) == old_hashes
    assert unused(user) == 10
    assert SecurityEvent.objects.filter(user=user).count() == 1  # Only the original enrollment.
    assert mfa.redeem_recovery_code(user, codes[0]) == old_factor


@pytest.mark.django_db
def test_a_successful_replacement_swaps_the_factor_and_codes(owner_a):
    user, _ = owner_a
    old_factor, old_codes = enroll(user)
    pending = TOTPDevice.objects.create(user=user, name="replacement", confirmed=False)

    new_factor, new_codes = mfa.activate_pending_factor(user, token_for(pending))

    assert new_factor.pk == pending.pk and new_factor.confirmed
    assert not TOTPDevice.objects.filter(pk=old_factor.pk).exists()
    assert mfa.redeem_recovery_code(user, old_codes[0]) is None  # Old codes went with the factor.
    assert mfa.redeem_recovery_code(user, new_codes[0]) == new_factor
    event = SecurityEvent.objects.get(user=user, action="mfa.factor_replaced")
    assert event.metadata["previous_factor_ids"] == [old_factor.pk]
    assert event.metadata["factor_id"] == new_factor.pk


@pytest.mark.django_db
def test_security_events_are_append_only_in_the_application_and_the_database(owner_a):
    user, _ = owner_a
    event = mfa.record_security_event(user, SecurityEvent.Action.MFA_ENROLLED, metadata={"factor_id": 1})

    with pytest.raises(ImmutableRowError):
        event.save()
    with pytest.raises(ImmutableRowError):
        event.delete()
    for attempt in (
        lambda: SecurityEvent.objects.filter(pk=event.pk).update(action="mfa.factor_replaced"),
        lambda: SecurityEvent.objects.filter(pk=event.pk).delete(),
    ):
        with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
            attempt()
    assert SecurityEvent.objects.get(pk=event.pk).action == "mfa.enrolled"


@pytest.mark.django_db
def test_security_event_metadata_rejects_codes_secrets_and_free_text(owner_a):
    user, _ = owner_a
    for metadata in ({"code": "123456"}, {"secret": "x"}, {"factor_id": "y" * 65}, {"factor_id": {"a": 1}}):
        with pytest.raises(mfa.UnsafeSecurityMetadata):
            mfa.record_security_event(user, SecurityEvent.Action.MFA_ENROLLED, metadata=metadata)
    assert not SecurityEvent.objects.exists()
