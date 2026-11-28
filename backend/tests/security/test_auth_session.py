import pytest

from tests.conftest import TEST_PASSWORD, csrf_token, signed_in

pytestmark = pytest.mark.django_db

LOGIN = "/api/v1/auth/login"


def test_csrf_endpoint_sets_cookie_and_is_not_cached(csrf_client):
    response = csrf_client.get("/api/v1/auth/csrf")

    assert response.status_code == 200
    assert "csrftoken" in response.cookies
    assert "no-store" in response["Cache-Control"]


def test_login_without_csrf_token_is_rejected(csrf_client, owner_a):
    user, _ = owner_a
    response = csrf_client.post(LOGIN, {"email": user.email, "password": TEST_PASSWORD}, format="json")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PERMISSION_DENIED"
    assert "_auth_user_id" not in csrf_client.session


def test_login_with_mismatched_csrf_token_is_rejected(csrf_client, owner_a):
    user, _ = owner_a
    csrf_token(csrf_client)
    response = csrf_client.post(
        LOGIN, {"email": user.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN="x" * 64
    )

    assert response.status_code == 403


def test_login_with_csrf_token_starts_session_and_rotates_key(csrf_client, owner_a):
    user, membership = owner_a
    token = csrf_token(csrf_client)
    csrf_client.cookies["sessionid"] = "attacker-fixed-session-id"
    response = csrf_client.post(
        LOGIN, {"email": "  OWNER@A.test", "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token
    )

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == user.email
    # A single membership is selected automatically.
    assert body["selected_tenant_id"] == str(membership.tenant_id)
    assert response.cookies["sessionid"].value != "attacker-fixed-session-id"


@pytest.mark.parametrize("email", ["owner@a.test", "nobody@a.test"])
def test_bad_credentials_get_one_generic_error(csrf_client, owner_a, email):
    token = csrf_token(csrf_client)
    response = csrf_client.post(
        LOGIN, {"email": email, "password": "wrong-password-value"}, format="json", HTTP_X_CSRFTOKEN=token
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert response.json()["error"]["message"] == "Invalid email or password."


def test_inactive_user_cannot_log_in(csrf_client, owner_a):
    user, _ = owner_a
    user.is_active = False
    user.save()
    token = csrf_token(csrf_client)
    response = csrf_client.post(
        LOGIN, {"email": user.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/auth/me"),
        ("post", "/api/v1/auth/logout"),
        ("post", "/api/v1/auth/select-tenant"),
        ("get", "/api/v1/tenant"),
        ("get", "/api/v1/members"),
        ("get", "/api/v1/members/9a3c2d10-1e4f-4a6b-b000-000000000001"),
    ],
)
def test_unauthenticated_requests_get_401_with_standard_error(api_client, method, path):
    response = getattr(api_client, method)(path, HTTP_X_REQUEST_ID="trace-123")

    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "NOT_AUTHENTICATED"
    assert error["request_id"] == "trace-123"
    assert response["X-Request-ID"] == "trace-123"


def test_unsafe_request_id_is_replaced(api_client):
    response = api_client.get("/api/v1/auth/me", HTTP_X_REQUEST_ID="bad id<script>")

    assert response["X-Request-ID"] != "bad id<script>"
    assert response.json()["error"]["request_id"] == response["X-Request-ID"]


def test_logout_requires_csrf_then_flushes_session(csrf_client, owner_a, tenant_a):
    user, _ = owner_a
    signed_in(csrf_client, user, tenant_a)

    assert csrf_client.post("/api/v1/auth/logout").status_code == 403
    assert csrf_client.get("/api/v1/auth/me").status_code == 200

    token = csrf_token(csrf_client)
    assert csrf_client.post("/api/v1/auth/logout", HTTP_X_CSRFTOKEN=token).status_code == 204
    assert csrf_client.get("/api/v1/auth/me").status_code == 401


def test_authenticated_mutation_requires_csrf(csrf_client, owner_a, tenant_a):
    user, _ = owner_a
    signed_in(csrf_client, user)
    response = csrf_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(tenant_a.id)}, format="json")

    assert response.status_code == 403


def test_successful_login_sets_fresh_session_timestamps_and_failure_does_not(csrf_client, owner_a):
    import time

    user, _ = owner_a
    token = csrf_token(csrf_client)

    # 1. Successful fresh login sets login_time and last_activity
    t0 = time.time()
    resp1 = csrf_client.post(
        LOGIN, {"email": user.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token
    )
    assert resp1.status_code == 200
    session1 = csrf_client.session
    login_time_1 = session1.get("login_time")
    last_act_1 = session1.get("last_activity")
    assert login_time_1 is not None and login_time_1 >= t0
    assert last_act_1 is not None and last_act_1 >= t0

    # 2. Failed login attempt within existing session does NOT refresh login_time.
    # Note: SessionExpiryMiddleware refreshes last_activity on authenticated requests (such as fetching
    # the CSRF token), but login_time must remain the original authenticated login timestamp.
    token = csrf_token(csrf_client)
    time.sleep(0.05)
    resp_failed = csrf_client.post(
        LOGIN, {"email": user.email, "password": "wrong-password"}, format="json", HTTP_X_CSRFTOKEN=token
    )
    assert resp_failed.status_code == 400
    session_after_fail = csrf_client.session
    assert session_after_fail.get("login_time") == login_time_1

    # 3. Successful re-login by same user refreshes login_time and last_activity with fresh values
    token = csrf_token(csrf_client)
    time.sleep(0.05)
    resp2 = csrf_client.post(
        LOGIN, {"email": user.email, "password": TEST_PASSWORD}, format="json", HTTP_X_CSRFTOKEN=token
    )
    assert resp2.status_code == 200
    session2 = csrf_client.session
    login_time_2 = session2.get("login_time")
    last_act_2 = session2.get("last_activity")
    assert login_time_2 > login_time_1
    assert last_act_2 > last_act_1
