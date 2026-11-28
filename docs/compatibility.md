# Compatibility record

Recorded 2026-09-28 during T01. It covers the **local Windows development environment only**. Linux images, CI and staging have not been tested (T16/T18).

## Host

| Item | Version |
|---|---|
| OS | Windows 10 Home 10.0.19045, AMD64 |
| Git | 2.52.0.windows.1 |
| Python | 3.12.10 (`py -3.12`, project `.venv`) |
| Node.js / npm | 24.19.0 / 11.17.0 |
| Docker | Client and server 29.7.2 (Docker Desktop, linux/amd64 engine); Compose plugin v5.5.1 |

## Services

| Service | Image |
|---|---|
| PostgreSQL | `postgres:17@sha256:d74eeac9a635390a49bc21bd49fccd973de707e2a53a76ac49b552b8712ec46f` (server 17.11) |

## Backend (resolved by pip-tools with hashes; see `backend/requirements*.txt` for all transitive pins)

| Package | Version | Guide line (§4.1) |
|---|---|---|
| Django | 5.2.17 | 5.2 LTS |
| djangorestframework | 3.17.2 | 3.16.x in the guide; **3.17.x per ADR-0002 (proposed)** because of 3.16 advisories |
| psycopg / psycopg-binary | 3.3.6 | 3.x, ≥3.1.8 |
| django-otp | 1.7.3 | 1.7.x (installed, not yet used; T07) |
| uvicorn | 0.54.0 | current stable |
| httpx | 0.28.1 | |
| boto3 | 1.43.103 | |
| Pillow | 12.3.0 | |
| jsonschema | 4.26.0 | |
| python-dotenv | 1.2.3 | |
| pytest / pytest-django | 9.1.1 / 4.14.0 | |
| ruff | 0.16.9 | |
| pip-audit | 2.10.1 | |
| locust | 2.46.6 | |
| PyYAML | 6.0.3 | Dev only; parses docs/openapi.yaml in contract tests (added T04) |

## Frontend (see `frontend/package-lock.json`)

| Package | Version | Guide line |
|---|---|---|
| vite | 8.3.1 | 8.3.x. `create-vite@8` templated `vite ^7.3.1`, so it was changed to `~8.3.1`. |
| @vitejs/plugin-react | 6.1.1 | Compatible with Vite 8 (peer `vite ^8.0.0`) |
| react / react-dom | 19.3.0 | 19.x |
| typescript | 5.9.3 | Version selected by the template |
| vitest | 5.0.2 | Dev only; peer `vite ^8.0.0` supported (added T04) |

## Known limitations

- The locks were resolved on Windows. Platform-specific markers such as `tzdata` and `colorama` have not been verified by a Linux install. T16 must re-resolve or verify them inside the Linux image.
- **§4.3 gate not yet run:** no Linux PostgreSQL test run, no image builds, and no login, CSRF mutation, photo upload or SSE checks. T01 checks only the local scaffold.
- `pip-audit` on 2026-09-28 found no known vulnerabilities in either lock after ADR-0002.
