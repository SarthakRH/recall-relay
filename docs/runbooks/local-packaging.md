# Local Container Packaging Runbook (T16 Preparation)

This runbook documents the local container-packaging foundation for Recall Relay based on commit `3455b4451b4e5f0562bd3015c9ab2395956dc21a`. It provides reproducible image builds, isolated local Docker Compose orchestration, and verified end-to-end containerized execution without altering existing application behavior.

## 1. Specifications & Image Identifiers

| Component | Image Identifier / Digest | Base Image & Version | Resource Limits | Execution User |
|---|---|---|---|---|
| **Backend** (`api`, `worker`, `migrate`) | `recallrelay-backend:test`<br>(Manifest: `sha256:0baa4774c939fa52393ebcfd279b8305943b61cbfa850b7e33d9a86165259225`) | `python:3.12-slim`<br>(Python 3.12.15) | API: `768m`<br>Worker: `1g`<br>Migrate: unlimited | `appuser`<br>(UID 1001, GID 1001) |
| **Frontend & Proxy** (`caddy`) | `recallrelay-frontend:test`<br>(Manifest: `sha256:f287d67aa2d8867c35e28e114a15a17fc9a67d736d90efc9d98c56d47fddcab8`) | Builder: `node:24-bookworm-slim` (Node 24.19.0 / npm 11.19.1)<br>Proxy: `caddy:2-alpine` (Caddy v2.11.7) | Proxy: `128m` | Non-root proxy user |
| **Database** (`db`) | `postgres:17@sha256:d74eeac9a635390a49bc21bd49fccd973de707e2a53a76ac49b552b8712ec46f` | PostgreSQL 17.11 | DB: `1g` | `postgres` (internal only) |

### Key Properties
- **Container-owned dependencies**: All Python packages installed via `pip install --no-cache-dir --require-hashes -r requirements.txt`. All frontend packages installed via `npm ci` from `package-lock.json`. No host volumes or worktree `node_modules` linked.
- **Identical backend image**: API and Worker use the exact same image and codebase.
- **Security posture**: Non-root runtime (`appuser`), read-only container root filesystems (`read_only: true`), `tmpfs: [/tmp]`, zero secrets embedded into image layers, database port 5432 kept strictly private on the internal Docker network.
- **Proxy configuration**: Loopback-bound (`127.0.0.1:8088`), `auto_https off` (no public certificate requests), strict security headers (CSP, nosniff, DENY, same-origin), immutable cache for `/assets/*`, no-store for `/index.html` and `/api/*`.

---

## 2. Step-by-Step Execution Sequence

### Step 2.1: Build Application Images
```bash
# Backend image (hashed requirements, non-root user, role-aware healthcheck)
docker build -f backend/Dockerfile -t recallrelay-backend:test .

# Frontend/proxy image (Node 24 builder stage + Caddy 2 runtime stage)
docker build -f ops/Dockerfile.frontend -t recallrelay-frontend:test .
```

### Step 2.2: Start Database & Apply Migrations
```bash
# Start isolated database container on internal network
docker compose -f compose.packaging.yaml up -d db

# Run all migrations through the one-shot migrate service
docker compose -f compose.packaging.yaml run --rm migrate

# Grant application role DML permissions on public schema
docker exec rr-pkg-smoke-db-1 psql -U postgres -d recallrelay -c \
  "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO recallrelay_app; \
   GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO recallrelay_app; \
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO recallrelay_app; \
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO recallrelay_app;"
```

### Step 2.3: Seed Synthetic Smoke Data
```bash
# Seeds public CPSC fixture, synthetic tenant, operator user, staged batch, and opens exact case
Get-Content ops/seed_smoke_data.py -Raw | docker compose -f compose.packaging.yaml run --rm -T migrate python manage.py shell
```

### Step 2.4: Start Services
```bash
# Starts API, 1-slot worker (no scheduler), and Caddy reverse proxy
docker compose -f compose.packaging.yaml up -d api worker caddy

# Verify all services report healthy
docker compose -f compose.packaging.yaml ps
```

### Step 2.5: Verify Smoke Flow
```bash
# Executes automated smoke verification script against http://127.0.0.1:8088
py -3.12 ops/verify_smoke_flow.py
```

### Step 2.6: Cleanup Disposable Resources
```bash
# Completely stops and removes all containers, networks, and volumes created for this task
docker compose -f compose.packaging.yaml down -v
```

---

## 3. Exact Verification Results

1. **Migrations**: 43 migrations applied cleanly (`accounts`, `admin`, `assistant`, `audit`, `auth`, `cases`, `common`, `contenttypes`, `inventory`, `jobs`, `notifications`, `otp_totp`, `recalls`, `sessions`).
2. **Health Check**:
   - `GET http://127.0.0.1:8088/api/v1/health/live` returned `200 OK`, `{"status": "ok"}`, `Server: uvicorn`, `Via: 1.1 Caddy`.
   - All 4 services reported `healthy` in Compose.
3. **Static Asset Serving & Caching**:
   - `GET http://127.0.0.1:8088/` returned `200 OK` (index.html).
   - `GET http://127.0.0.1:8088/assets/index-PH0oDHbP.css` returned `200 OK` with `Cache-Control: public, max-age=31536000, immutable`.
4. **CSRF & Sign-in**:
   - `GET /api/v1/auth/csrf` successfully issued CSRF token and set cookie.
   - `POST /api/v1/auth/login` authenticated `operator@smoke.test` with CSRF enforcement, rotating session and issuing `sessionid` and `csrftoken` cookies.
5. **Tenant Scoping**:
   - `GET /api/v1/auth/me` identified memberships; `POST /api/v1/auth/select-tenant` established active tenant context (`smoke-tenant`).
6. **Synthetic Photo Processing Flow**:
   - `POST /api/v1/cases/{case_id}/photos` accepted multipart synthetic PNG, quarantined bytes, enqueued `cases.process_photo` job with `status=pending`.
   - Worker (1 slot) claimed job, executed memory-limited sandboxed decode/re-encode in child process, wrote sanitized derivative to evidence storage, and updated status to `ready`.
   - `GET /api/v1/cases/{case_id}/photos/{photo_id}/content` returned sanitized derivative with `Content-Type: image/png` and `Cache-Control: private, no-store`.
   - `POST /api/v1/cases/{case_id}/photos/{photo_id}/evidence` with `Idempotency-Key` attached photo to case as accepted evidence.

---

## 4. Remaining Dependencies & Explicitly Unverified Gates

The following items are deliberately deferred to subsequent milestones and remain unverified:
- **Production Sizing & Tuning**: Memory budgets under concurrent multi-tenant load, ASGI process scaling, worker slot saturation, connection pool tuning.
- **Public Domain & TLS**: Real public DNS hostname, Let's Encrypt / ZeroSSL automatic ACME challenges, HSTS rollout, CDN caching policy.
- **Production Infrastructure & Cloud**: AWS Lightsail VM deployment, Amazon S3 evidence bucket storage, Amazon SES transactional email, OpenRouter live AI routing.
- **Backup & Recovery (T17)**: Automated snapshotting, WAL archiving, off-host dump verification, and drill restore runbook.
