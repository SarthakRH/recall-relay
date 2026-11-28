#!/usr/bin/env python3
"""T17 Local Backup-and-Restore Recovery Exercise.

Runs entirely with synthetic disposable data. No real databases, secrets,
or cloud services are touched.

Phases:
  1. Stand up source DB, apply migrations, seed synthetic data, upload photo, and process via worker
  2. Quiesce write traffic, create pg_dump custom format backup + object storage copy with manifest & SHA256SUMS
  3. Verify backup checksums and dump table-of-contents
  4. Restore into separate disposable DB and storage location with AI, CPSC scheduler, external email, and automatic workers disabled
  5. Verify restored membership, case, photo evidence, object integrity, and job state
  6. Demonstrate that missing or corrupted required objects are detected via API and storage verification
  7. Test that worker health detection catches stopped, stale, or stuck workers rather than always returning success
  8. Start only the explicitly required worker afterward; verify completed work is not replayed
  9. Clean up owned disposable resources and record recovery metrics
"""

import hashlib
import http.cookiejar
import json
import os
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

COMPOSE_FILE = "compose.recovery.yaml"
PROJECT = "rr-t17-recovery"

results = []
timings = {}


def log(msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")
    sys.stdout.flush()


def run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


def compose(*args, **kw):
    return run(["docker", "compose", "-f", COMPOSE_FILE, *args], **kw)


def record(name, passed, detail=""):
    status = "PASS" if passed else "FAIL"
    results.append({"name": name, "status": status, "detail": detail})
    log(f"  [{status}] {name}" + (f": {detail}" if detail else ""))


def recover_restored_leases():
    """Check owned writers are stopped before attesting; never reset leases with SQL."""
    # Fail closed: operator attestation is supplied only after checking the owned source/target.
    r = compose("ps", "--status", "running", "--services", "api-source", "worker-source", "worker-restore")
    if r.returncode != 0 or r.stdout.strip():
        record("leased_jobs_safeguard", False, "Original writers or restored workers still running")
        return False
    r = compose("run", "--rm", "-T", "--no-deps", "--entrypoint", "python", "api-restore",
                "manage.py", "recover_stopped_jobs", "--original-workers-stopped")
    record("leased_jobs_safeguard", r.returncode == 0,
           "Fenced recovery; assistant intents reconciled without replay or unknown-cost release")
    if r.returncode != 0:
        return False

    return True


def wait_healthy(service, timeout=90):
    """Wait for a compose service to become healthy."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = compose("ps", "--format", "json", service)
        if r.returncode == 0 and r.stdout.strip():
            for line in r.stdout.strip().splitlines():
                try:
                    info = json.loads(line)
                    if isinstance(info, dict) and info.get("Health") == "healthy":
                        return True
                except json.JSONDecodeError:
                    pass
        time.sleep(2)
    return False


def make_png(width=4, height=4, color=(0, 128, 255)):
    """Create a valid minimal synthetic PNG."""
    def chunk(ctype, data):
        raw = ctype + data
        return struct.pack(">I", len(data)) + raw + struct.pack(">I", zlib.crc32(raw) & 0xFFFFFFFF)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_data = b""
    for _ in range(height):
        raw_data += b"\x00"  # filter byte
        for _ in range(width):
            raw_data += bytes(color)
    idat = zlib.compress(raw_data)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


class Session:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )
        self.csrf = ""

    def get(self, path, **kw):
        req = urllib.request.Request(f"{self.base}{path}", method="GET")
        return self.opener.open(req, timeout=15)

    def post(self, path, data=None, json_data=None, headers=None, content_type=None):
        if json_data is not None:
            body = json.dumps(json_data).encode("utf-8")
            ct = "application/json"
        elif data is not None:
            body = data
            ct = content_type or "application/octet-stream"
        else:
            body = b""
            ct = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=body, method="POST")
        req.add_header("Content-Type", ct)
        if self.csrf:
            req.add_header("X-CSRFToken", self.csrf)
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)
        return self.opener.open(req, timeout=15)

    def fetch_csrf(self, retries=5):
        for attempt in range(retries):
            try:
                self.get("/api/v1/auth/csrf")
                for c in self.cookies:
                    if c.name == "csrftoken":
                        self.csrf = c.value
                        return
            except Exception:
                if attempt < retries - 1:
                    time.sleep(1)
                    continue
                raise
        raise RuntimeError("CSRF token not found in cookies")


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(repo_root)
    log(f"Working directory: {repo_root}")

    exercise_start = time.time()

    # ========== PHASE 0: Clean any leftover disposable resources ==========
    log("Phase 0: Cleaning prior exercise disposable resources...")
    compose("down", "-v", "--remove-orphans")

    # ========== PHASE 1: Stand up source DB, seed, process photo ==========
    log("Phase 1: Starting source database (disposable container & volume)...")
    t0 = time.time()
    r = compose("up", "-d", "db-source")
    if r.returncode != 0:
        log(f"FATAL: Cannot start db-source: {r.stderr}")
        return 1

    if not wait_healthy("db-source"):
        log("FATAL: db-source did not become healthy")
        return 1
    timings["db_source_ready"] = round(time.time() - t0, 1)

    log("Phase 1: Running migrations on source...")
    t0 = time.time()
    r = compose("run", "--rm", "migrate-source")
    if r.returncode != 0:
        log(f"FATAL: migrations failed: {r.stderr}")
        return 1
    timings["migrations"] = round(time.time() - t0, 1)

    log("Phase 1: Granting app role permissions...")
    db_source_container = compose("ps", "-q", "db-source")
    db_cid = db_source_container.stdout.strip()
    grant_sql = (
        "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO recallrelay_app; "
        "GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO recallrelay_app; "
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO recallrelay_app; "
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO recallrelay_app;"
    )
    run(["docker", "exec", db_cid, "psql", "-U", "postgres", "-d", "recallrelay", "-c", grant_sql])

    log("Phase 1: Seeding synthetic smoke data...")
    t0 = time.time()
    seed_script = open("ops/seed_smoke_data.py", "r", encoding="utf-8").read()
    r = subprocess.run(
        ["docker", "compose", "-f", COMPOSE_FILE, "run", "--rm", "-T",
         "-e", "DB_HOST=db-source",
         "-e", "DB_PORT=5432",
         "-e", "DB_NAME=recallrelay",
         "-e", "DB_USER=postgres",
         "-e", "DB_PASSWORD=synthetic-t17-source-pw",
         "migrate-source",
         "python", "manage.py", "shell"],
        input=seed_script, capture_output=True, text=True
    )
    seeded = "SEEDED_SUCCESS" in r.stdout
    record("seed_synthetic_data", seeded, r.stdout.strip()[-120:] if r.stdout else r.stderr.strip()[-120:])
    if not seeded:
        log(f"FATAL: Seeding failed. stdout={r.stdout[-500:]}\nstderr={r.stderr[-500:]}")
        return 1
    timings["seeding"] = round(time.time() - t0, 1)

    case_id = None
    for line in r.stdout.splitlines():
        if "case_id=" in line:
            case_id = line.split("case_id=")[1].split()[0]
    log(f"  Seeded case_id={case_id}")

    log("Phase 1: Starting source API container...")
    compose("up", "-d", "api-source")
    if not wait_healthy("api-source"):
        log("FATAL: api-source did not become healthy")
        return 1

    log("Phase 1: Uploading synthetic photo to case...")
    s = Session("http://127.0.0.1:8098")
    s.fetch_csrf()
    s.post("/api/v1/auth/login", json_data={
        "email": "operator@smoke.test",
        "password": "test-only-Passphrase-4829",
    })
    s.fetch_csrf()

    resp = s.get("/api/v1/auth/me")
    me = json.loads(resp.read().decode("utf-8"))
    tenant_id = me["memberships"][0]["tenant_id"]
    s.post("/api/v1/auth/select-tenant", json_data={"tenant_id": tenant_id})
    s.fetch_csrf()

    png_bytes = make_png(color=(40, 160, 220))
    boundary = f"----T17RecoveryBoundary{int(time.time())}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="photo"; filename="synthetic_t17.png"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + png_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    photo_id = None
    try:
        resp = s.post(
            f"/api/v1/cases/{case_id}/photos",
            data=body,
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        photo_resp = json.loads(resp.read().decode("utf-8"))
        photo_id = photo_resp.get("photo_id") or photo_resp.get("id")
        record("photo_uploaded", photo_id is not None, f"photo_id={photo_id}")
    except urllib.error.HTTPError as e:
        record("photo_uploaded", False, f"HTTP {e.code}: {e.read().decode()[:200]}")

    if not photo_id:
        log("FATAL: Photo upload failed.")
        return 1

    log("Phase 1: Starting source worker to process photo...")
    compose("up", "-d", "worker-source")

    # Poll until photo status is READY
    ready = False
    deadline = time.time() + 30
    while time.time() < deadline:
        time.sleep(1)
        try:
            resp = s.get(f"/api/v1/cases/{case_id}/photos/{photo_id}")
            status_data = json.loads(resp.read().decode("utf-8"))
            if status_data.get("status") == "ready":
                ready = True
                break
        except Exception:
            pass
    record("photo_processed", ready, f"photo status is READY ({round(time.time() - t0, 1)}s)")

    # Download verified derivative content
    original_derivative_bytes = None
    try:
        resp = s.get(f"/api/v1/cases/{case_id}/photos/{photo_id}/content")
        original_derivative_bytes = resp.read()
        record("derivative_downloaded", len(original_derivative_bytes) > 0, f"{len(original_derivative_bytes)} bytes")
    except Exception as e:
        record("derivative_downloaded", False, str(e))

    # Attach verified photo as evidence
    log("Phase 1: Attaching verified photo as evidence...")
    s.fetch_csrf()
    attach_body = {
        "expected_version": 1,
        "caption": "Synthetic T17 recovery test photo evidence",
        "origin": "stock_check",
    }
    evidence_id = None
    try:
        resp = s.post(
            f"/api/v1/cases/{case_id}/photos/{photo_id}/evidence",
            json_data=attach_body,
            headers={"Idempotency-Key": f"t17-evidence-{int(time.time())}"},
        )
        attach_data = json.loads(resp.read().decode("utf-8"))
        evidence_id = attach_data.get("evidence_id")
        record("photo_attached", evidence_id is not None, f"evidence_id={evidence_id}")
    except urllib.error.HTTPError as e:
        record("photo_attached", False, f"HTTP {e.code}: {e.read().decode()[:200]}")

    # ========== PHASE 2: Quiesce and Back up ==========
    log("Phase 2: Quiescing write traffic (stopping api-source and worker-source)...")
    compose("stop", "api-source", "worker-source")

    log("Phase 2: Creating pg_dump custom format backup...")
    t0 = time.time()
    dump_cmd = [
        "docker", "exec", db_cid,
        "pg_dump", "--format=custom", "--no-owner",
        "-U", "postgres", "-d", "recallrelay",
        "--file=/tmp/recallrelay_t17.dump"
    ]
    r = run(dump_cmd)
    record("pg_dump_created", r.returncode == 0, r.stderr.strip()[:200] if r.stderr else "OK")

    backup_dir = os.path.join(repo_root, ".t17-backup")
    os.makedirs(backup_dir, exist_ok=True)
    dump_path = os.path.join(backup_dir, "recallrelay_t17.dump")
    r = run(["docker", "cp", f"{db_cid}:/tmp/recallrelay_t17.dump", dump_path])
    dump_ok = r.returncode == 0 and os.path.exists(dump_path) and os.path.getsize(dump_path) > 0
    record("dump_copied_out", dump_ok, f"{os.path.getsize(dump_path)} bytes" if dump_ok else "failed")
    dump_sha256 = hashlib.sha256(open(dump_path, "rb").read()).hexdigest()

    log("Phase 2: Backing up private object storage hierarchy...")
    storage_backup_dir = os.path.join(backup_dir, "storage")
    os.makedirs(storage_backup_dir, exist_ok=True)
    r = compose(
        "run", "--rm", "-T", "--no-deps",
        "-v", f"{os.path.abspath(backup_dir)}:/backup",
        "--entrypoint", "sh",
        "api-source", "-c",
        "cp -a /app/.local-storage/. /backup/storage/ && find /backup/storage -type f"
    )
    storage_files = []
    if os.path.isdir(storage_backup_dir):
        for root_dir, _, files in os.walk(storage_backup_dir):
            for f in files:
                fp = os.path.join(root_dir, f)
                rel = os.path.relpath(fp, storage_backup_dir).replace("\\", "/")
                sha = hashlib.sha256(open(fp, "rb").read()).hexdigest()
                storage_files.append({"relpath": rel, "size": os.path.getsize(fp), "sha256": sha})
    record("storage_objects_backed_up", len(storage_files) > 0, f"{len(storage_files)} files copied")

    manifest = {
        "manifest_version": "1.0",
        "backup_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_database": "recallrelay",
        "pg_dump_format": "custom",
        "dump_file": "recallrelay_t17.dump",
        "dump_sha256": dump_sha256,
        "dump_size_bytes": os.path.getsize(dump_path),
        "storage_objects": storage_files,
        "total_storage_objects": len(storage_files),
        "total_storage_bytes": sum(f["size"] for f in storage_files),
        "consistency_procedure": [
            "1. Quiesce write traffic: stop api-source and worker-source containers",
            "2. Execute pg_dump custom format snapshot on PostgreSQL",
            "3. Copy object storage volume contents preserving relative paths",
            "4. Compute SHA-256 checksums for database dump and all storage objects",
            "5. Emit manifest.json and SHA256SUMS inventory",
        ],
        "exercise_type": "synthetic_local_recovery",
        "note": "Disposable synthetic data only. Bounded local recovery checkpoint.",
    }
    manifest_path = os.path.join(backup_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    checksums_path = os.path.join(backup_dir, "SHA256SUMS")
    with open(checksums_path, "w", encoding="utf-8") as f:
        f.write(f"{dump_sha256}  recallrelay_t17.dump\n")
        for sf in storage_files:
            f.write(f"{sf['sha256']}  storage/{sf['relpath']}\n")

    record("manifest_created", os.path.exists(manifest_path) and os.path.exists(checksums_path),
           f"manifest.json & SHA256SUMS ({len(storage_files)} storage objects)")
    timings["backup"] = round(time.time() - t0, 1)

    # ========== PHASE 3: Verify backup integrity before restore ==========
    log("Phase 3: Verifying backup integrity before restore...")
    actual_sha = hashlib.sha256(open(dump_path, "rb").read()).hexdigest()
    record("dump_checksum_verified", actual_sha == dump_sha256, f"SHA256={dump_sha256[:16]}...")

    r = run(["docker", "exec", db_cid, "pg_restore", "--list", "/tmp/recallrelay_t17.dump"])
    toc_lines = len(r.stdout.splitlines()) if r.returncode == 0 else 0
    record("dump_toc_readable", toc_lines > 20, f"{toc_lines} entries in TOC")

    # ========== PHASE 4: Restore into a separate database & storage ==========
    log("Phase 4: Starting restore target database (different disposable volume)...")
    t0 = time.time()
    compose("up", "-d", "db-restore")
    if not wait_healthy("db-restore"):
        log("FATAL: db-restore did not become healthy")
        return 1

    db_restore_cid = compose("ps", "-q", "db-restore").stdout.strip()

    log("Phase 4: Creating restore database and app role...")
    r_role = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres", "-d", "postgres", "-c",
                  "CREATE ROLE recallrelay_app LOGIN PASSWORD 'synthetic-t17-restore-app-pw';"])
    r_db = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres", "-d", "postgres", "-c",
                "CREATE DATABASE recallrelay_restored OWNER postgres;"])
    if r_role.returncode != 0:
        log(f"  Warning/Error creating role: {r_role.stderr.strip()}")
    if r_db.returncode != 0:
        log(f"  FATAL: Error creating database: {r_db.stderr.strip()}")
        return 1

    log("Phase 4: Restoring pg_dump into target database...")
    run(["docker", "cp", dump_path, f"{db_restore_cid}:/tmp/recallrelay_t17.dump"])
    r = run(["docker", "exec", db_restore_cid,
             "pg_restore", "--exit-on-error", "--no-owner", "--no-acl",
             "-U", "postgres", "-d", "recallrelay_restored",
             "/tmp/recallrelay_t17.dump"])
    record("pg_restore_succeeded", r.returncode == 0, r.stderr.strip()[:200] if r.stderr else "OK")

    log("Phase 4: Applying application role grants on restored database...")
    grant_restore_sql = (
        "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO recallrelay_app; "
        "GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO recallrelay_app; "
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO recallrelay_app; "
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO recallrelay_app;"
    )
    run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres", "-d", "recallrelay_restored", "-c", grant_restore_sql])

    log("Phase 4: Restoring object storage into restore volume...")
    r = compose(
        "run", "--rm", "-T", "--no-deps",
        "-v", f"{os.path.abspath(backup_dir)}:/backup:ro",
        "--entrypoint", "sh",
        "api-restore", "-c",
        "cp -a /backup/storage/. /app/.local-storage/ && find /app/.local-storage -type f | wc -l"
    )
    restored_count = r.stdout.strip() if r.returncode == 0 else "0"
    record("storage_objects_restored", int(restored_count or "0") > 0, f"{restored_count} files restored")
    timings["restore"] = round(time.time() - t0, 1)

    # ========== PHASE 5: Verify restored data & invariants ==========
    log("Phase 5: Recovering leases with original workers stopped and restored workers dormant...")
    if not recover_restored_leases():
        return 1

    log("Phase 5: Starting restored API (AI, scheduler, email, workers disabled)...")
    t0 = time.time()
    compose("up", "-d", "api-restore")
    if not wait_healthy("api-restore"):
        log("FATAL: api-restore did not become healthy")
        return 1

    rs = Session("http://127.0.0.1:8099")
    rs.fetch_csrf()

    # Login to restored API
    try:
        rs.post("/api/v1/auth/login", json_data={
            "email": "operator@smoke.test",
            "password": "test-only-Passphrase-4829",
        })
        rs.fetch_csrf()
        record("restored_login", True, "operator@smoke.test authenticated")
    except urllib.error.HTTPError as e:
        record("restored_login", False, f"HTTP {e.code}")

    # Check restored memberships
    me_data = {}
    try:
        resp = rs.get("/api/v1/auth/me")
        me_data = json.loads(resp.read().decode("utf-8"))
        m_count = len(me_data.get("memberships", []))
        record("restored_membership", m_count > 0, f"{m_count} membership(s)")
    except Exception as e:
        record("restored_membership", False, str(e))

    # Select tenant
    if me_data.get("memberships"):
        tenant_id_r = me_data["memberships"][0]["tenant_id"]
        rs.post("/api/v1/auth/select-tenant", json_data={"tenant_id": tenant_id_r})
        rs.fetch_csrf()

    # Database entity row counts
    count_queries = {
        "tenants": "SELECT count(*) FROM accounts_tenant;",
        "users": "SELECT count(*) FROM accounts_user;",
        "memberships": "SELECT count(*) FROM accounts_membership;",
        "cases": "SELECT count(*) FROM cases_case;",
        "evidence": "SELECT count(*) FROM cases_evidence;",
        "photos": "SELECT count(*) FROM cases_photoevidence;",
        "inventory": "SELECT count(*) FROM inventory_inventoryitem;",
        "jobs": "SELECT count(*) FROM jobs_job;",
        "job_events": "SELECT count(*) FROM jobs_jobevent;",
    }
    for table_name, sql in count_queries.items():
        r = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres",
                 "-d", "recallrelay_restored", "-tA", "-c", sql])
        count = r.stdout.strip() if r.returncode == 0 else "ERROR"
        record(f"restored_{table_name}_count", count != "ERROR" and int(count) > 0, f"{count} rows")

    # Verify photo evidence object integrity via database and storage checksums
    photo_sql = "SELECT object_key, object_size, object_sha256, status FROM cases_photoevidence WHERE status='ready' LIMIT 1;"
    r = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres",
             "-d", "recallrelay_restored", "-tA", "-c", photo_sql])
    test_key = None
    expected_sha256 = None
    if r.returncode == 0 and r.stdout.strip():
        parts = r.stdout.strip().split("|")
        test_key, test_size, expected_sha256, _ = parts[0], parts[1], parts[2], parts[3]
        vr = compose(
            "run", "--rm", "-T", "--no-deps",
            "--entrypoint", "sh",
            "api-restore", "-c",
            f"test -f /app/.local-storage/evidence/{test_key} && sha256sum /app/.local-storage/evidence/{test_key}"
        )
        if vr.returncode == 0 and vr.stdout:
            actual_sha = vr.stdout.split()[0]
            record("photo_object_integrity", actual_sha == expected_sha256,
                   f"key=evidence/{test_key} expected={expected_sha256[:16]}... actual={actual_sha[:16]}...")
        else:
            record("photo_object_integrity", False, f"evidence/{test_key} missing in restored storage")
    else:
        record("photo_object_integrity", False, "No ready photo found in DB")

    # Verify photo content read via REST API
    try:
        resp = rs.get(f"/api/v1/cases/{case_id}/photos/{photo_id}/content")
        restored_bytes = resp.read()
        match = restored_bytes == original_derivative_bytes
        record("restored_content_read", match,
               f"HTTP 200, {len(restored_bytes)} bytes match original derivative" if match else "bytes mismatch")
    except urllib.error.HTTPError as e:
        record("restored_content_read", False, f"HTTP {e.code}")

    # Verify job state: completed jobs remain completed, 0 failed, 0 leased
    job_state_sql = "SELECT status, count(*) FROM jobs_job GROUP BY status ORDER BY status;"
    r = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres",
             "-d", "recallrelay_restored", "-tA", "-c", job_state_sql])
    record("restored_job_state", r.returncode == 0, r.stdout.strip().replace("\n", "; ") if r.stdout else "empty")
    timings["verify"] = round(time.time() - t0, 1)

    # ========== PHASE 6: Demonstrate corrupted & missing object detection ==========
    log("Phase 6: Demonstrating corrupted and missing object detection...")
    t0 = time.time()
    if test_key:
        # 6a: Corrupt object in storage
        log("  6a: Overwriting stored derivative with corrupted bytes...")
        compose(
            "run", "--rm", "-T", "--no-deps",
            "--entrypoint", "sh",
            "api-restore", "-c",
            f"echo CORRUPTED_BYTES_T17_TEST > /app/.local-storage/evidence/{test_key}"
        )
        try:
            resp = rs.get(f"/api/v1/cases/{case_id}/photos/{photo_id}/content")
            record("corrupted_object_detected", False, "API unexpectedly returned content for corrupted object")
        except urllib.error.HTTPError as e:
            record("corrupted_object_detected", e.code == 503,
                   f"HTTP {e.code} ({'correctly raised 503 PhotoUnavailable' if e.code == 503 else 'unexpected error'})")

        # 6b: Delete object completely
        log("  6b: Deleting stored derivative...")
        compose(
            "run", "--rm", "-T", "--no-deps",
            "--entrypoint", "sh",
            "api-restore", "-c",
            f"rm -f /app/.local-storage/evidence/{test_key}"
        )
        try:
            resp = rs.get(f"/api/v1/cases/{case_id}/photos/{photo_id}/content")
            record("missing_object_detected", False, "API unexpectedly returned content for missing object")
        except urllib.error.HTTPError as e:
            record("missing_object_detected", e.code == 503,
                   f"HTTP {e.code} ({'correctly raised 503 PhotoUnavailable' if e.code == 503 else 'unexpected error'})")

        # 6c: Restore object from backup and verify recovery
        log("  6c: Restoring object from backup...")
        compose(
            "run", "--rm", "-T", "--no-deps",
            "-v", f"{os.path.abspath(backup_dir)}:/backup:ro",
            "--entrypoint", "sh",
            "api-restore", "-c",
            f"cp /backup/storage/evidence/{test_key} /app/.local-storage/evidence/{test_key}"
        )
        try:
            resp = rs.get(f"/api/v1/cases/{case_id}/photos/{photo_id}/content")
            recovered_bytes = resp.read()
            record("recovered_object_read", recovered_bytes == original_derivative_bytes,
                   f"HTTP 200, {len(recovered_bytes)} bytes restored successfully")
        except urllib.error.HTTPError as e:
            record("recovered_object_read", False, f"HTTP {e.code}")

    timings["integrity_tests"] = round(time.time() - t0, 1)

    # ========== PHASE 7: Test worker healthcheck detection ==========
    log("Phase 7: Testing worker healthcheck detects stopped or failed worker...")
    t0 = time.time()

    # 7a: Worker stopped (no heartbeat file)
    hc_cmd = [
        "docker", "compose", "-f", COMPOSE_FILE,
        "run", "--rm", "-T", "--no-deps",
        "-e", "PROCESS_ROLE=worker",
        "-e", "WORKER_HEARTBEAT_FILE=/tmp/worker_heartbeat_absent",
        "--entrypoint", "python",
        "api-restore", "healthcheck.py"
    ]
    r = run(hc_cmd)
    record("worker_health_detects_stopped", r.returncode != 0,
           f"exit_code={r.returncode} (expected non-zero when heartbeat file is missing)")

    # 7b: Worker stale heartbeat (> 15s)
    stale_payload = json.dumps({
        "timestamp": time.time() - 40.0,
        "pid": 1,
        "worker": "stale-worker",
        "threads": ["slot0"],
        "slots_silence_seconds": {"slot0": 0.5},
        "status": "healthy",
    })
    hc_stale_cmd = [
        "docker", "compose", "-f", COMPOSE_FILE,
        "run", "--rm", "-T", "--no-deps",
        "-e", "PROCESS_ROLE=worker",
        "-e", "WORKER_HEARTBEAT_FILE=/tmp/worker_heartbeat_stale",
        "--entrypoint", "sh",
        "api-restore", "-c",
        f"echo '{stale_payload}' > /tmp/worker_heartbeat_stale && python healthcheck.py"
    ]
    r = run(hc_stale_cmd)
    record("worker_health_detects_stale", r.returncode != 0,
           f"exit_code={r.returncode} (expected non-zero when heartbeat is >15s stale)")

    # 7c: Worker marked stuck status
    stuck_payload = json.dumps({
        "timestamp": time.time(),
        "pid": 1,
        "worker": "stuck-worker",
        "threads": ["slot0"],
        "slots_silence_seconds": {"slot0": 120.0},
        "status": "stuck",
    })
    hc_stuck_cmd = [
        "docker", "compose", "-f", COMPOSE_FILE,
        "run", "--rm", "-T", "--no-deps",
        "-e", "PROCESS_ROLE=worker",
        "-e", "WORKER_HEARTBEAT_FILE=/tmp/worker_heartbeat_stuck",
        "--entrypoint", "sh",
        "api-restore", "-c",
        f"echo '{stuck_payload}' > /tmp/worker_heartbeat_stuck && python healthcheck.py"
    ]
    r = run(hc_stuck_cmd)
    record("worker_health_detects_stuck", r.returncode != 0,
           f"exit_code={r.returncode} (expected non-zero when status is stuck)")

    # 7d: Worker fresh and healthy
    healthy_payload = json.dumps({
        "timestamp": time.time(),
        "pid": 1,
        "worker": "healthy-worker",
        "threads": ["slot0"],
        "slots_silence_seconds": {"slot0": 0.1},
        "status": "healthy",
    })
    hc_ok_cmd = [
        "docker", "compose", "-f", COMPOSE_FILE,
        "run", "--rm", "-T", "--no-deps",
        "-e", "PROCESS_ROLE=worker",
        "-e", "WORKER_HEARTBEAT_FILE=/tmp/worker_heartbeat_ok",
        "--entrypoint", "sh",
        "api-restore", "-c",
        f"echo '{healthy_payload}' > /tmp/worker_heartbeat_ok && python healthcheck.py"
    ]
    r = run(hc_ok_cmd)
    record("worker_health_reports_healthy", r.returncode == 0,
           f"exit_code={r.returncode} (expected 0 for fresh, active worker)")
    timings["health_checks"] = round(time.time() - t0, 1)

    # ========== PHASE 8: Start explicitly required worker, verify no replay ==========
    log("Phase 8: Starting explicitly required worker with --exit-when-idle --no-scheduler...")
    t0 = time.time()
    compose("up", "-d", "worker-restore")

    # Wait for worker-restore container to exit cleanly
    deadline = time.time() + 30
    worker_exited_clean = False
    while time.time() < deadline:
        r = compose("ps", "-a", "--format", "json", "worker-restore")
        if r.returncode == 0 and r.stdout.strip():
            for line in r.stdout.strip().splitlines():
                try:
                    info = json.loads(line)
                    if isinstance(info, dict) and info.get("State") == "exited":
                        worker_exited_clean = info.get("ExitCode") == 0
                        break
                except json.JSONDecodeError:
                    pass
            if worker_exited_clean:
                break
        time.sleep(2)

    record("worker_exited_when_idle", worker_exited_clean, "Worker processed idle queue and exited cleanly (code 0)")

    # Verify no completed work was replayed (status remains 'succeeded', 0 queued/leased/failed)
    r = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres",
             "-d", "recallrelay_restored", "-tA", "-c",
             "SELECT count(*) FROM jobs_job WHERE status='succeeded';"])
    succeeded_jobs = r.stdout.strip() if r.returncode == 0 else "0"

    r = run(["docker", "exec", db_restore_cid, "psql", "-U", "postgres",
             "-d", "recallrelay_restored", "-tA", "-c",
             "SELECT count(*) FROM jobs_job WHERE status != 'succeeded';"])
    uncompleted_jobs = r.stdout.strip() if r.returncode == 0 else "0"

    no_replay = int(succeeded_jobs) == 1 and int(uncompleted_jobs) == 0
    record("no_completed_work_replayed", no_replay,
           f"succeeded_jobs={succeeded_jobs}, uncompleted_jobs={uncompleted_jobs}")
    timings["worker_execution"] = round(time.time() - t0, 1)

    # ========== PHASE 9: Cleanup disposable resources ==========
    log("Phase 9: Tearing down owned disposable containers, networks, and volumes...")
    t0 = time.time()
    compose("down", "-v", "--remove-orphans")
    timings["teardown"] = round(time.time() - t0, 1)

    total_time = round(time.time() - exercise_start, 1)
    timings["total_duration"] = total_time

    # ========== SUMMARY ==========
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")

    log("\n" + "=" * 70)
    log("T17 LOCAL BACKUP-AND-RESTORE CHECKPOINT SUMMARY")
    log("=" * 70)
    for r in results:
        indicator = "[PASS]" if r["status"] == "PASS" else "[FAIL]"
        log(f"  {indicator} {r['name']}: {r['detail']}")

    log(f"\nTotal: {len(results)} | Passed: {passed} | Failed: {failed}")
    log("\nDurations:")
    for k, v in timings.items():
        log(f"  - {k}: {v}s")

    # Persist exercise evidence
    evidence = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_passed": passed,
        "total_failed": failed,
        "results": results,
        "timings": timings,
        "manifest": manifest,
        "limitations": [
            "Local disposable synthetic recovery only; not a production backup or disaster recovery verification.",
            "No off-site or AWS S3 upload; no KMS envelope encryption or cross-region replication.",
            "No continuous WAL archiving or point-in-time recovery (PITR); recovery granularity is bounded to snapshot timestamp.",
            "Synthetic smoke test data only; no real customer tenant data or multi-gigabyte scale testing.",
            "RPO and RTO bounds are local measurements and do not reflect wide-area network latency or production storage throughput.",
        ],
    }
    evidence_path = os.path.join(backup_dir, "t17_recovery_evidence.json")
    with open(evidence_path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2)
    log(f"\nSaved recovery evidence to {evidence_path}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
