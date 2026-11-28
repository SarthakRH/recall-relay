"""Verify sign-in, CSRF, and synthetic photo-processing flow against local container stack."""

import http.cookiejar
import json
import time
import urllib.parse
import urllib.request
import uuid

BASE_URL = "http://127.0.0.1:8088"
TEST_EMAIL = "operator@smoke.test"
TEST_PASSWORD = "test-only-Passphrase-4829"

# 1x1 red PNG bytes
SYNTHETIC_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def run_smoke_verification():
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))

    print("Step 1: Requesting CSRF token from /api/v1/auth/csrf...")
    req = urllib.request.Request(f"{BASE_URL}/api/v1/auth/csrf")
    with opener.open(req) as resp:
        assert resp.status == 200, f"Expected 200, got {resp.status}"
        data = json.loads(resp.read().decode("utf-8"))
        csrf_token = data["csrf_token"]
        print(f"  Received CSRF token: {csrf_token[:10]}...")

    print("Step 2: Testing login with CSRF enforcement (/api/v1/auth/login)...")
    login_payload = json.dumps({"email": TEST_EMAIL, "password": TEST_PASSWORD}).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}/api/v1/auth/login",
        data=login_payload,
        headers={
            "Content-Type": "application/json",
            "X-CSRFToken": csrf_token,
        },
        method="POST",
    )
    with opener.open(req) as resp:
        assert resp.status == 200, f"Login failed: {resp.status}"
        login_res = json.loads(resp.read().decode("utf-8"))
        user_email = login_res.get("user", {}).get("email") or login_res.get("email")
        print(f"  Successfully signed in as: {user_email}")

    # Check cookies
    cookies = {c.name: c.value for c in cookie_jar}
    assert "sessionid" in cookies, "Missing sessionid cookie"
    assert "csrftoken" in cookies, "Missing csrftoken cookie"
    print(f"  Session established: sessionid={cookies['sessionid'][:8]}..., csrftoken={cookies['csrftoken'][:8]}...")

    print("Step 3: Fetching active user identity and tenant context (/api/v1/auth/me)...")
    req = urllib.request.Request(f"{BASE_URL}/api/v1/auth/me")
    with opener.open(req) as resp:
        me_data = json.loads(resp.read().decode("utf-8"))
        memberships = me_data.get("memberships", [])
        assert len(memberships) > 0, "No memberships found for user"
        tenant_id = memberships[0]["tenant_id"]
        print(f"  User belongs to tenant: {tenant_id} ({memberships[0].get('tenant_name')})")

    # Select tenant
    req = urllib.request.Request(
        f"{BASE_URL}/api/v1/auth/select-tenant",
        data=json.dumps({"tenant_id": tenant_id}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-CSRFToken": cookies["csrftoken"],
        },
        method="POST",
    )
    with opener.open(req) as resp:
        assert resp.status == 200, f"Tenant selection failed: {resp.status}"
        print("  Tenant selected in session context.")

    print("Step 4: Fetching open cases (/api/v1/cases)...")
    req = urllib.request.Request(f"{BASE_URL}/api/v1/cases")
    with opener.open(req) as resp:
        cases_data = json.loads(resp.read().decode("utf-8"))
        cases_list = cases_data if isinstance(cases_data, list) else cases_data.get("results", [])
        assert len(cases_list) > 0, "No cases found"
        case_id = cases_list[0]["id"]
        case_version = cases_list[0]["version"]
        print(f"  Found case: {case_id} (version: {case_version})")

    print(f"Step 5: Uploading synthetic photo to case {case_id} (/api/v1/cases/{case_id}/photos)...")
    boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="photo"; filename="synthetic-smoke.png"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + SYNTHETIC_PNG_BYTES + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(
        f"{BASE_URL}/api/v1/cases/{case_id}/photos",
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-CSRFToken": cookies["csrftoken"],
        },
        method="POST",
    )
    with opener.open(req) as resp:
        assert resp.status == 201, f"Photo upload failed: {resp.status}"
        upload_data = json.loads(resp.read().decode("utf-8"))
        photo_id = upload_data["photo_id"]
        initial_status = upload_data["status"]
        print(f"  Photo uploaded: id={photo_id}, initial_status={initial_status}")

    print("Step 6: Waiting for worker to process photo into verified derivative...")
    ready = False
    status_data = None
    for attempt in range(25):
        time.sleep(1)
        req = urllib.request.Request(f"{BASE_URL}/api/v1/cases/{case_id}/photos/{photo_id}")
        with opener.open(req) as resp:
            status_data = json.loads(resp.read().decode("utf-8"))
            current_status = status_data["status"]
            print(f"  Poll attempt {attempt + 1}: photo status = {current_status}")
            if current_status == "ready":
                ready = True
                break
            elif current_status == "failed":
                raise RuntimeError(f"Photo processing failed: {status_data}")

    assert ready, f"Photo processing timed out without reaching ready state: {status_data}"
    print("  Photo processing completed by worker: status is READY!")

    print(f"Step 7: Downloading verified photo derivative (/api/v1/cases/{case_id}/photos/{photo_id}/content)...")
    req = urllib.request.Request(f"{BASE_URL}/api/v1/cases/{case_id}/photos/{photo_id}/content")
    with opener.open(req) as resp:
        assert resp.status == 200, f"Photo content download failed: {resp.status}"
        content_type = resp.headers.get("Content-Type")
        cache_control = resp.headers.get("Cache-Control")
        photo_bytes = resp.read()
        print(f"  Downloaded {len(photo_bytes)} bytes (Content-Type: {content_type}, Cache-Control: {cache_control})")

    print(f"Step 8: Attaching verified photo as evidence (/api/v1/cases/{case_id}/photos/{photo_id}/evidence)...")
    attach_body = json.dumps({
        "expected_version": case_version,
        "caption": "Synthetic packaging smoke test evidence",
        "origin": "stock_check",
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}/api/v1/cases/{case_id}/photos/{photo_id}/evidence",
        data=attach_body,
        headers={
            "Content-Type": "application/json",
            "X-CSRFToken": cookies["csrftoken"],
            "Idempotency-Key": f"smoke-key-{uuid.uuid4().hex[:16]}",
        },
        method="POST",
    )
    with opener.open(req) as resp:
        assert resp.status == 201, f"Photo attach failed: {resp.status}"
        attach_data = json.loads(resp.read().decode("utf-8"))
        evidence_id = attach_data["evidence_id"]
        print(f"  Successfully attached photo as evidence: evidence_id={evidence_id}")

    print("\nALL SMOKE VERIFICATIONS PASSED SUCCESSFULLY!")


if __name__ == "__main__":
    run_smoke_verification()
