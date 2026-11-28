"""T07: login and MFA attempt limits. Admission is atomic across connections; at most 5 attempts begin."""

import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.test import APIClient

from accounts import mfa, views
from accounts.models import AttemptLimit, RecoveryCode
from tests.conftest import TEST_PASSWORD
from tests.security.test_mfa import login

LIMIT = AttemptLimit.MAX_ATTEMPTS  # 5
LOGIN = "/api/v1/auth/login"
THREAD_TIMEOUT = 30


def run_concurrently(work, contenders):
    """Start `contenders` threads together. Every thread must finish; each returns
    ("ok", value) or ("error", repr). Each thread uses, then closes, its own connection."""
    barrier = threading.Barrier(contenders)
    outcomes = [None] * contenders

    def run(index):
        try:
            prepared = work.prepare(index) if hasattr(work, "prepare") else None
            barrier.wait(timeout=THREAD_TIMEOUT)
            outcomes[index] = ("ok", work(index, prepared))
        except BaseException as exc:  # Every failure is captured and asserted on, never lost.
            outcomes[index] = ("error", repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(contenders)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=THREAD_TIMEOUT)
    assert [t.name for t in threads if t.is_alive()] == [], "a thread did not finish"
    errors = [o for o in outcomes if o is None or o[0] == "error"]
    assert errors == [], errors
    return [value for _, value in outcomes]


def row(key):
    return AttemptLimit.objects.get(key=key)


# --- AttemptLimit.admit: the boundary, fresh and existing rows ---------------------------------


@pytest.mark.django_db
def test_a_fresh_key_admits_exactly_the_limit_then_refuses():
    results = [AttemptLimit.admit("fresh") for _ in range(LIMIT + 3)]

    assert results == [True] * LIMIT + [False] * 3
    assert row("fresh").attempts == LIMIT + 1  # Capped: "refused", not a growing count.


@pytest.mark.django_db
def test_an_existing_unexpired_row_admits_only_the_remaining_attempts():
    AttemptLimit.objects.create(key="existing", attempts=3, expires_at=timezone.now() + timedelta(minutes=4))
    expires = row("existing").expires_at

    assert [AttemptLimit.admit("existing") for _ in range(4)] == [True, True, False, False]
    assert row("existing").expires_at == expires  # The window does not slide.


@pytest.mark.django_db
def test_an_expired_window_restarts_at_the_new_attempt():
    AttemptLimit.objects.create(
        key="expired", attempts=LIMIT + 1, expires_at=timezone.now() - timedelta(seconds=1)
    )

    assert AttemptLimit.admit("expired") is True
    restarted = row("expired")
    assert restarted.attempts == 1 and restarted.expires_at > timezone.now() + timedelta(seconds=290)


@pytest.mark.django_db
def test_clear_resets_the_limit():
    for _ in range(LIMIT + 1):
        AttemptLimit.admit("cleared")
    AttemptLimit.clear("cleared")

    assert AttemptLimit.admit("cleared") is True and row("cleared").attempts == 1


@pytest.mark.parametrize("existing_attempts", [None, 2])
@pytest.mark.django_db(transaction=True)
def test_concurrent_admissions_never_exceed_the_limit(existing_attempts):
    key = "concurrent"
    if existing_attempts is not None:
        AttemptLimit.objects.create(
            key=key, attempts=existing_attempts, expires_at=timezone.now() + timedelta(minutes=4)
        )
    allowed = LIMIT - (existing_attempts or 0)
    contenders = 12

    results = run_concurrently(lambda index, _: AttemptLimit.admit(key), contenders)

    assert len(results) == contenders and all(isinstance(r, bool) for r in results)
    assert results.count(True) == allowed and results.count(False) == contenders - allowed
    assert row(key).attempts == LIMIT + 1


# --- Login ---------------------------------------------------------------------------------------


def count_password_checks(monkeypatch):
    calls, lock = [], threading.Lock()
    real = views.authenticate

    def counting(*args, **kwargs):
        with lock:
            calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(views, "authenticate", counting)
    return calls


def post_login(client, email, password):
    return client.post(LOGIN, {"email": email, "password": password}, format="json")


@pytest.mark.django_db
def test_login_boundary_keeps_the_generic_error_and_skips_the_password_check(
    api_client, owner_a, monkeypatch
):
    user, _ = owner_a
    checks = count_password_checks(monkeypatch)
    wrong = [post_login(api_client, user.email, "wrong-password-value") for _ in range(LIMIT)]
    # Over the limit even the right password, in another letter case, is refused unchecked.
    refused = post_login(api_client, user.email.upper(), TEST_PASSWORD)

    assert [r.status_code for r in wrong] == [400] * LIMIT

    def contract(response):  # Everything but the per-request ID.
        return {k: v for k, v in response.json()["error"].items() if k != "request_id"}

    assert refused.status_code == 400 and contract(refused) == contract(wrong[0])
    assert refused.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert len(checks) == LIMIT
    assert "owner" not in AttemptLimit.objects.get().key  # The address is not stored in clear.


@pytest.mark.django_db
def test_a_successful_login_clears_the_limit(api_client, owner_a):
    user, _ = owner_a
    for _ in range(LIMIT - 1):
        assert post_login(api_client, user.email, "wrong-password-value").status_code == 400

    assert post_login(api_client, user.email, TEST_PASSWORD).status_code == 200
    assert not AttemptLimit.objects.exists()
    assert post_login(APIClient(), user.email, "wrong-password-value").status_code == 400  # Fresh window.


@pytest.mark.django_db(transaction=True)
def test_concurrent_wrong_logins_check_at_most_five_passwords(owner_a, monkeypatch):
    user, _ = owner_a
    checks = count_password_checks(monkeypatch)
    contenders = 10

    responses = run_concurrently(
        lambda index, _: post_login(APIClient(), user.email, "wrong-password-value"), contenders
    )

    assert [r.status_code for r in responses] == [400] * contenders
    assert {r.json()["error"]["code"] for r in responses} == {"INVALID_CREDENTIALS"}
    assert len(checks) == LIMIT


# --- MFA verification -----------------------------------------------------------------------------


def confirmed_factor(user):
    pending = TOTPDevice.objects.create(user=user, name="default", confirmed=False)
    device, codes = mfa.activate_pending_factor(user, str(totp(pending.bin_key)).zfill(6))
    return device, codes


def wrong_code(device) -> str:
    valid = {str(totp(device.bin_key, drift=d)).zfill(6) for d in (-1, 0, 1)}
    return next(c for c in (f"{n:06d}" for n in range(1_000_000)) if c not in valid)


@pytest.mark.django_db
def test_mfa_boundary_refuses_without_consuming_a_valid_recovery_code(api_client, owner_a):
    user, _ = owner_a
    device, codes = confirmed_factor(user)
    login(api_client, user)
    url = reverse("mfa-verify")

    wrong = [api_client.post(url, {"code": wrong_code(device)}) for _ in range(LIMIT)]
    refused = api_client.post(url, {"code": codes[0]})

    assert [r.status_code for r in wrong] == [400] * LIMIT
    assert refused.status_code == 403
    assert RecoveryCode.objects.filter(user=user, used_at__isnull=True).count() == 10  # Not checked.


@pytest.mark.django_db(transaction=True)
def test_concurrent_wrong_mfa_codes_admit_exactly_five(owner_a):
    user, _ = owner_a
    device, _ = confirmed_factor(user)
    code = wrong_code(device)
    contenders = 10

    class Verify:
        def prepare(self, index):
            client = APIClient()
            login(client, user)  # Each request has its own session and connection.
            return client

        def __call__(self, index, client):
            return client.post(reverse("mfa-verify"), {"code": code})

    responses = run_concurrently(Verify(), contenders)

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [400] * LIMIT + [403] * (contenders - LIMIT)
    assert row(views.mfa_attempt_key(user)).attempts == LIMIT + 1
