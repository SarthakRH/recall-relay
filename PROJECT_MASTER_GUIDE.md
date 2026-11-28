# Recall Relay — Project Master Guide

**Document version:** 1.0
**Research and design date:** 27 September 2026
**Status:** proposed implementation specification; application not implemented, tested or deployed by this document
**Intended release:** a small, supervised consumer-product recall investigation service
**Hosted AI access:** OpenRouter only
**Canonical filename:** `PROJECT_MASTER_GUIDE.md`

## How to use this guide

This is the central build and operations reference for **Recall Relay**, the project selected for learning and independently demonstrating useful AI/software engineering. Follow the ordered tasks in section 11; use the other sections as their contracts. Keep the first deliverable small: a real public recall, clearly synthetic inventory, an ambiguous candidate, a request for evidence, and a human-reviewed resolution.

The Jarvis reference contributes the interaction idea: a conversational, case-aware workspace with visible progress and structured action cards. The default implementation uses an ordinary application backend with OpenRouter. It does not depend on the Jarvis repository's agent runtime, subscription, Node bridge, arbitrary MCP tools, wake word, or audiovisual assets. Original product branding is Recall Relay.

**Evidence labels used throughout:**

- **Verified documentation:** an official source describes a feature, supported version or price; linked near the relevant claim and checked on the date above. This is not an account-level integration test.
- **Design decision:** the proposed engineering contract for this project. Change it through the decision log.
- **Illustrative code:** a focused implementation example, not a complete application or tested deployment script.
- **Launch gate:** evidence that must exist before the stated release can be used with customers.

No implementation, benchmark, restored backup, customer interview, payment, legal review or deployment is claimed complete. All application-specific files, commands, tables and endpoints below are **to be created**, unless explicitly described as an existing source document. Shell examples are instructions for the future build, not commands executed to create this guide.

### Contents

1. [Product definition and boundaries](#1-product-definition-and-boundaries)
2. [Requirements and explicit assumptions](#2-requirements-and-explicit-assumptions)
3. [Architecture and network boundaries](#3-architecture-and-network-boundaries)
4. [Technology and compatibility decisions](#4-technology-and-compatibility-decisions)
5. [Repository, configuration and development](#5-repository-configuration-and-development)
6. [Data, state and consistency](#6-data-state-and-consistency)
7. [API and integration contracts](#7-api-and-integration-contracts)
8. [Bounded agent implementation](#8-bounded-agent-implementation)
9. [OpenRouter and spending controls](#9-openrouter-and-spending-controls)
10. [Frontend and Jarvis-inspired interaction](#10-frontend-and-jarvis-inspired-interaction)
11. [Ordered implementation tasks](#11-ordered-implementation-tasks)
12. [Tests, evaluations and release gates](#12-tests-evaluations-and-release-gates)
13. [Hosting selection and deployment](#13-hosting-selection-and-deployment)
14. [Production operations](#14-production-operations)
15. [Cost model](#15-cost-model)
16. [Launch and continuity](#16-launch-and-continuity)

## 1. Product definition and boundaries

### 1.1 Problem and first customer

A small reseller may hold stock with incomplete manufacturer, model, serial or date-code information. A public recall notice can describe affected products differently from the reseller's inventory. Someone must assemble evidence, identify uncertain matches, request missing identifiers, record an accountable decision and track the operational response.

Recall Relay coordinates that investigation. Its value hypothesis is **less repeated evidence gathering and fewer unresolved cases**, with a traceable explanation for each decision. It is not established that customers will pay, that current inventory is sufficiently complete, or that automation improves outcomes. Validate those claims with a real operator before widening the product.

**Initial scope:** one nonfood consumer-product category under CPSC coverage. For development, use **portable electric space heaters as a provisional category**, with synthetic inventory and public notices. This category choice is an assumption, not a validated commercial selection. Replace it before freezing evaluation fixtures if a participating reseller operates another suitable category. Do not mix food, medicines, vehicles, vaccines or building-code workflows into version 1.

The earlier home-build shortlist discussed a food-oriented Divert variant. The later combined ranking and independent validation narrowed Recall Relay to CPSC consumer products. This guide follows that later scope. It does not alter the campaign calendar or establish skill mastery.

### 1.2 Users and authority

| Role | Job | Allowed application authority |
|---|---|---|
| Operator | Import inventory, inspect stock, supply identifiers | Create evidence, comment, acknowledge an assigned action |
| Reviewer | Compare evidence and choose the next operational step | Approve a specific proposal, reject it, close or reopen a case |
| Tenant owner | Manage the business workspace | Invite/revoke members, assign roles, set lower budgets, export/delete data |
| Platform operator | Run the software | Deploy, monitor and restore; no routine browsing of customer evidence |
| Case assistant | Gather and organize bounded evidence | Read permitted case context and draft proposals; no independent approval |

A user can hold multiple roles. Tenant-owner status does not automatically grant reviewer authority. Platform support access requires a time-limited, recorded support grant. In a one-person demo, the same human may act as operator and reviewer, and the interface labels that situation. A production customer may require two different people; make that a tenant policy.

### 1.3 End-to-end workflow

1. Import a UTF-8 CSV of inventory batches, preserving raw identifiers and provenance.
2. Ingest public CPSC notices into immutable revisions.
3. Run deterministic candidate matching. Missing identifiers produce uncertainty, never clearance.
4. Open a case for a candidate and show the inventory and notice side by side.
5. A bounded assistant requests the next useful evidence, such as a model label or serial photo. A human approves creating the task assigned to another workspace member.
6. The member submits evidence through the authenticated application. For supplier correspondence, the operator manually transcribes or uploads permitted evidence and records its origin; version 1 does not automatically email suppliers.
7. Reassess using the new evidence. Prepare a proposal for an **application hold record**, further investigation, or a documented decision by the reviewer.
8. The reviewer sees the exact affected stock, source revision, reasons and limits, then approves or rejects.
9. The application records the authorized change once. A stock operator separately acknowledges any physical action and supplies evidence. The software cannot infer that an item was physically isolated.
10. The reviewer closes the investigation with a resolution reason and evidence. Later source changes can reopen it.

### 1.4 Included and excluded capabilities

**Version 1 includes:** invite-only workspaces, CSV imports, restricted photo uploads, CPSC ingestion, candidate search, evidence tasks, one bounded agent, review/approval, internal hold records, acknowledgements, audit export, source freshness indicators, deployment and recovery controls. Account invitation/reset emails are transactional infrastructure; case tasks remain in the app.

**Excluded:** automatic physical quarantine, disposal, resale approval, refunds, regulator submissions, POS writes, supplier email automation, scraping authenticated sites, legal compliance certification, guarantees of product safety, emergency alerting, public registration, subscriptions/billing, universal personal-assistant tools, foundation-model training and unrestricted browser/shell access. PDFs, spreadsheets with macros and arbitrary documents are excluded from initial uploads; add a sandboxed parsing pipeline only when needed.

**No-match wording:** “No candidate found in the screened source set as of [time]. Coverage and identifiers may be incomplete.” Never display “safe,” “recall-free,” or a green release badge based only on a search result.

### 1.5 Success and production readiness

Business validation targets, not promises: recruit one accountable operator; observe at least ten representative investigations; compare median active handling time against their existing process; seek a 25% reduction without worse evidence quality; establish willingness to use and pay separately. Record sample size and selection bias. Synthetic evaluations do not prove customer savings.

Engineering targets appear in sections 2 and 12. For this product, **production-ready means ready for a contracted, limited, supervised pilot whose customer accepts the documented coverage, availability, retention and recovery limits**. It requires tested authorization, reliable saved work, controlled AI costs, a fresh-source monitor, reviewed evidence, a successful restore drill and named support coverage. It does not mean high availability, complete recall detection or autonomous safety decision-making. If the customer needs continuous urgent recall response, this architecture and staffing model are insufficient.

## 2. Requirements and explicit assumptions

### 2.1 Initial operating envelope

| Item | Proposed pilot requirement | Change trigger |
|---|---|---|
| Tenancy | Up to 5 businesses, 25 named users total | More tenants require renewed isolation and capacity tests |
| Concurrent use | 10 active users; 2 concurrent AI runs system-wide | Sustained queue wait above 30 seconds: inspect bottleneck before scaling |
| Inventory | 50,000 active rows total; imports up to 5,000 rows/5 MiB | Larger imports: streamed staging and partitioned processing |
| Investigations | 1,000 agent-assisted investigations/month for costing | More calls per case or higher volume requires new budget measurements |
| API load | 5 requests/second sustained; 20/second short bursts | Rebenchmark on the actual VM; do not infer capacity from this table |
| Database | Up to 10 GiB including indexes, jobs and audit | Above 60% disk use or rising query latency: expand or separate DB |
| Objects | 20 GiB active evidence/feed snapshots initially | Retention and versions count toward bills; alert at tenant quotas |
| API performance | p95 reads <500 ms, writes <800 ms at target load | Excludes network upload duration, feed fetch and model inference |
| AI performance | p95 normal run <90 seconds; hard active-run deadline 180 seconds | Waiting for human input creates a persisted pause, not a long request |
| Availability | Internal target 99.5% monthly HTTP availability | Includes planned downtime; 30-day error budget is 216 minutes |
| Support | Named business-hours coverage agreed with pilot | No staffed coverage means no urgent operational reliance |
| Recovery | RPO ≤6 hours; RTO ≤4 hours after operator response begins | 24/7 RTO requires staffed response; tighter RPO needs WAL/PITR |
| Feed | Poll every 6 hours; stale after 12 hours without verified ingestion | No claim that upstream publishes immediately or completely |
| Initial cash budget | Plan approximately $55–$65/month including paid external monitoring, before tax and labor | Hard system AI budget $10/month; host/storage require separate controls |
| Privacy | Business identifiers, staff accounts, restricted photos; no consumer records | Sensitive data or regional AI residency requirements block launch pending redesign |

The dollar ceiling is a planning assumption, not a budget the user has approved spending. Existing laptop, internet and electricity are not free economically, but no new hardware is required. Use local development until the vertical slice and recovery controls justify hosting. Estimated effort is not a promise about the user's current ability or campaign schedule.

### 2.2 Functional acceptance requirements

- Every business record is tenant-scoped. Cross-tenant reads and writes fail, including file downloads, SSE and exports.
- Every consequential change has a recorded human actor, exact proposal, evidence revision, timestamp and outcome.
- Every candidate explains which fields matched, which disagreed and which are missing.
- CSV import is previewed before commit; invalid rows never silently disappear.
- Jobs survive worker restarts. Repeated submissions do not duplicate business effects.
- Model downtime leaves inventory, evidence, search and manual review usable.
- Source revisions and inventory changes invalidate affected approvals and stale analyses.
- Cancellation preserves already committed results, stops future work where possible and reports uncertainty about in-flight external requests.
- Deletion covers active records, objects, cached output and eventual backup expiry, with an explicit retention policy.

### 2.3 Privacy and customer assumptions

Store application data in AWS `us-east-1`. This does **not** establish US-only processing by OpenRouter or its providers. The default Standard OpenRouter plan does not supply an in-region guarantee; region-specific routing is a different paid-plan decision. Only minimized identifiers and needed evidence excerpts leave the application for AI. No names, addresses, customer lists or original photos go to a model by default.

At tenant onboarding, disclose processors, purpose, source coverage, retention and human-review responsibility. Record tenant consent to hosted AI processing separately from an individual approval to change a case. An owner can disable AI. Staff can complete the workflow manually. Real-image model processing requires a separate enabled policy and the image evaluation gate; no silent upload to a vision provider.

## 3. Architecture and network boundaries

### 3.1 Default components

Use a **modular monolith**: one Django codebase, one PostgreSQL database, a separate worker process from the same application image, and a React frontend served by Caddy. PostgreSQL holds the durable job queue. Amazon S3 stores immutable source snapshots, sanitized evidence and database backups in separate private buckets. OpenRouter is the only hosted inference gateway. SES sends account invitations and recovery messages; case notifications are persisted in-app.

No Redis, Kafka, vector database, Kubernetes, separate agent microservice, paid OCR engine or GPU is required. A small, well-tested database queue still teaches leases, retries, idempotency and recovery. It has an operational cost in code maintenance; replace it with an established queue if workload or team needs exceed section 6's bounded contract.

```mermaid
flowchart LR
  subgraph Internet[Public network]
    U[Authenticated browser]
    CPSC[CPSC public recall API]
    OR[OpenRouter and eligible model provider]
    EMAIL[Amazon SES]
  end
  subgraph VM[Lightsail VM in us-east-1]
    C[Caddy HTTPS and static React assets]
    A[Django ASGI API]
    W[Worker and scheduler]
    subgraph Private[Private Docker network - no published DB port]
      DB[(PostgreSQL: cases, jobs, budgets, audit)]
    end
    B[Host backup timer]
  end
  S3[(Private S3 evidence bucket)]
  BK[(Private S3 backup bucket)]
  U -->|HTTPS 443| C
  C -->|internal HTTP 8000| A
  A --> DB
  A -->|validated upload and authorized download| S3
  W --> DB
  W -->|HTTPS read only| CPSC
  W -->|HTTPS minimized inference| OR
  W -->|account email API| EMAIL
  W --> S3
  B -->|consistent pg_dump| DB
  B -->|HTTPS restricted backup identity| BK
```

The Docker network is private to the host, not a separate managed VPC security boundary. The host administrator can access its containers. S3 and external APIs use TLS over public endpoints; no NAT gateway, load balancer or PrivateLink is bought for the pilot. Host egress is constrained by application allowlists and IAM; a future regulated environment may need stronger network enforcement.

### 3.2 Representative case request

```mermaid
sequenceDiagram
  actor Reviewer
  participant UI as React
  participant API as Django
  participant DB as PostgreSQL
  participant Worker
  participant AI as OpenRouter
  Reviewer->>UI: Investigate this candidate
  UI->>API: POST agent-runs with idempotency key
  API->>DB: Check tenant and insert run + queued job atomically
  API-->>UI: 202 with run ID and status URL
  Worker->>DB: Lease job and reserve AI budget
  Worker->>AI: Minimized context, constrained tools
  AI-->>Worker: Tool request or structured result
  Worker->>DB: Validate, append events, save draft proposal
  UI->>API: Poll status or resume SSE events
  API-->>UI: Evidence, progress and approval card
  Reviewer->>UI: Approve exact application hold
  UI->>API: Proposal ID, version, digest, idempotency key
  API->>DB: Lock case; revalidate; approval + hold + audit in one transaction
  API-->>UI: Confirmed application record; physical action still pending
```

### 3.3 Data flow and trust

```mermaid
flowchart TD
  R[Public notice or uploaded evidence - untrusted content] --> V[Bounded parsing and normalization]
  V --> I[Immutable source/evidence revision]
  I --> M[Deterministic candidate matching]
  M --> X[Case-specific context assembly]
  X --> L[Bounded model tool loop]
  L --> P[Schema and provenance checks]
  P --> D[Draft proposal]
  D --> H[Human approval plus current-version validation]
  H --> T[Transactional application action]
  T --> K[Separate operator acknowledgement]
```

Neither a CSV cell, notice, photo transcription, model response nor source URL can grant permissions. Authentication, tenant selection, tools, spend limits and state transitions are enforced by backend code. The browser never calls OpenRouter directly.

## 4. Technology and compatibility decisions

### 4.1 Supported baseline

Use the latest security patch **within these selected lines**, then commit exact dependency locks and container digests. The table establishes documented compatibility; it does not claim the unbuilt dependency set has passed integration tests.

| Layer | Baseline | Responsibility and rationale |
|---|---|---|
| Server OS | Ubuntu 24.04 LTS, x86-64 | Predictable Linux deployment; Docker-supported distribution |
| Python | 3.12.x | User's available local runtime; supported by Django 5.2 |
| Web framework | Django 5.2 LTS | ORM, migrations, sessions, CSRF, admin and password handling reduce custom infrastructure |
| REST API | Django REST Framework 3.16.x, latest patched compatible release | Serializers, permissions and API contracts; upgrade if the line loses security support |
| Database | PostgreSQL 17.x | Transactions, constraints, full-text search and durable job leasing |
| DB driver | psycopg 3.x, at least 3.1.8 | Django-supported adapter; test binary distribution on Windows and Linux |
| MFA | django-otp 1.7.x | TOTP and recovery-token primitives; application must implement secure enrollment/recovery |
| ASGI server | Current stable Uvicorn, exact lock | HTTP and async event streams; one process initially, measured before increasing |
| Frontend build | Node.js 24 LTS; Vite 8.3.x | Node used for development/build, not another production server |
| UI | React 19.x, TypeScript version compatible with the selected Vite template | Accessible typed workspace; no server-rendering requirement |
| HTTP/model client | HTTPX, JSON Schema validator, exact stable locks | Explicit OpenRouter request handling and validation |
| Cloud client | boto3, exact stable lock | S3 and SES API access; no model-provider SDK required |
| Photos | Pillow, current patched release | Decode limits, orientation correction, re-encoding and metadata removal |
| Reverse proxy | Caddy 2.x, exact image digest | TLS termination and serving static assets |
| Packaging | Docker Engine + Compose v2; pip-tools + npm lockfile | Reproducible application images and dependency installation |
| Tests | pytest/pytest-django, Playwright, Vitest, Locust | Database behavior, browser flows, UI and workload tests |

Compatibility evidence: [Django Python support](https://docs.djangoproject.com/en/5.2/faq/install/), [Django PostgreSQL/psycopg requirements](https://docs.djangoproject.com/en/5.2/ref/databases/), [DRF release notes](https://www.django-rest-framework.org/community/release-notes/), [django-otp change log](https://django-otp-official.readthedocs.io/en/stable/changes.html), [PostgreSQL support policy](https://www.postgresql.org/support/versioning/), [Node releases](https://nodejs.org/en/about/previous-releases), [Vite requirements](https://vite.dev/guide/), [Vite supported lines](https://vite.dev/releases), [React versions](https://react.dev/versions). Verified 2026-09-27. Vite's support window moves quickly; recheck before installing months later.

### 4.2 Why Django instead of a thinner API framework

FastAPI is viable, but this application also needs accounts, tenant administration, migrations, sessions, recovery and operational screens. Django reduces the amount of authentication and administration infrastructure the learner must invent. React still provides the Jarvis-inspired interaction. This is a proposed implementation choice, not a claim that existing application code already uses Django.

### 4.3 Compatibility gate before committing a baseline

Resolve dependencies on Python 3.12; run `python -m pip check`; run tests against PostgreSQL 17 on Linux; run `npm ci` and `npm run build` using Node 24; build both images; execute a login, CSRF-protected mutation, photo upload and SSE reconnect. Record exact versions, image digests, OS, CPU architecture and results in `docs/compatibility.md`. Lock transitive dependencies. A package resolver succeeding is necessary but insufficient evidence of compatibility. Do not copy a pre-release template or float production images on `latest`.

## 5. Repository, configuration and development

### 5.1 Intended repository layout

```text
recall-relay/
  PROJECT_MASTER_GUIDE.md
  README.md                         # shortest reproducible setup
  .env.example                     # placeholders only
  .gitignore                       # secrets, dumps, uploads, local state
  compose.yaml                     # local db/api/worker; loopback ports
  compose.prod.yaml                # explicit production-only definition
  compose.migrate.yaml             # one-shot service with migration-role credentials
  backend/
    manage.py
    requirements.in
    requirements.txt               # generated exact hashed runtime lock
    requirements-dev.in
    requirements-dev.txt           # generated test/tool lock
    pyproject.toml                  # lint and pytest settings
    Dockerfile
    config/{settings.py,urls.py,asgi.py}
    accounts/                      # user, memberships, MFA, invitation flows
    inventory/                     # import staging and stock revisions
    recalls/                       # CPSC adapter, snapshots, revisions
    cases/                         # evidence, proposals, approvals, holds
    jobs/                          # leases, scheduler, retry policies
    agent/                         # tools, prompts, schemas, OpenRouter client
    usage/                         # reservations, limits and reconciliation
    audit/                         # append-only application events and exports
    notifications/                 # in-app tasks and account-email outbox
    common/                        # scoped access, errors, IDs, storage, clock
    tests/{unit,integration,security,fixtures}/
  frontend/
    package.json
    package-lock.json
    vite.config.ts
    src/{api,auth,pages,components,case-workspace,styles}/
    tests/
  evaluation/
    README.md                      # labels, provenance, split rules
    schemas/
    fixtures/{public,synthetic,adversarial}/
    manifests/                     # hashes and source/permission records
    reports/                       # measured model comparisons
  tests/e2e/
  tests/load/locustfile.py
  ops/
    Caddyfile
    Dockerfile.frontend             # builds React and Caddy image
    bootstrap-db.sql                # roles/grants, no embedded passwords
    backup.sh
    restore.sh
    deploy.sh
    systemd/                       # backup and maintenance timers
  docs/
    openapi.yaml
    architecture-decisions/
    runbooks/
    compatibility.md
    implementation-status.md
    threat-model.md
    data-retention.md
    release-evidence/
  .github/workflows/ci.yml          # if GitHub is chosen; CI is provider-portable
```

Within each Django app, create `models.py`, `services.py`, `selectors.py`, `serializers.py`, `views.py`, `urls.py`, `migrations/` and tests when that responsibility exists. Business mutations go through services, not duplicated in views and agent tools. `selectors.py` requires tenant context. Tools invoke the same services as UI buttons.

### 5.2 Environment separation

| Environment | Data and credentials | Runtime |
|---|---|---|
| Local | Synthetic data; console account email; optional capped development OpenRouter key | Local filesystem storage adapter, PostgreSQL container, Django and Vite |
| Staging | Synthetic/anonymized fixtures; distinct DB, buckets and keys | Same images on an ephemeral 4 GiB VM; no shared production DB |
| Production | Approved customer data; restricted server credentials | Caddy, API, worker, PostgreSQL and scheduled backups |

Local storage implements the same storage interface as S3; it is not evidence of S3 integration. Staging must exercise S3 permissions and restoration. Production settings must refuse startup if debug is enabled, secrets are blank/placeholders, hosts are wildcarded, storage is local, or `APP_MODE=demo` is combined with customer-data flags.

### 5.3 Safe `.env.example`

The application must explicitly load a local `.env` during development using `python-dotenv`, or receive environment variables through Compose. Django does not automatically read this file. Production receives a restricted environment file outside the checkout; no frontend `VITE_` secret variables.

```dotenv
APP_ENV=local
APP_MODE=demo
APP_ORIGIN=http://localhost:5173
DJANGO_DEBUG=true
DJANGO_SECRET_KEY=
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:5173
DB_HOST=localhost
DB_PORT=5432
DB_NAME=recallrelay
DB_USER=recallrelay_app
DB_PASSWORD=
STORAGE_BACKEND=local
LOCAL_STORAGE_ROOT=./.local-storage
AWS_DEFAULT_REGION=us-east-1
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
S3_EVIDENCE_BUCKET=
OPENROUTER_API_KEY=
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_PRIMARY_MODEL=google/gemini-2.5-flash-lite
OPENROUTER_FALLBACK_MODEL=openai/gpt-4.1-mini
AI_ENABLED=false
AI_ALLOW_IMAGES=false
AI_MONTHLY_SYSTEM_LIMIT_USD=10.00
AI_MONTHLY_TENANT_LIMIT_USD=2.00
AI_DAILY_USER_LIMIT_USD=0.25
AI_RUN_LIMIT_USD=0.05
AI_MAX_CONCURRENT_RUNS=2
AI_MAX_MODEL_ATTEMPTS_PER_RUN=5
CPSC_API_URL=https://www.saferproducts.gov/RestWebServices/Recall
FEED_POLL_HOURS=6
FEED_STALE_HOURS=12
EMAIL_BACKEND=console
SES_FROM_ADDRESS=
SESSION_COOKIE_SECURE=false
CSRF_COOKIE_SECURE=false
LOG_LEVEL=INFO
```

Separate operator-only backup configuration: `S3_BACKUP_BUCKET`, `BACKUP_AWS_PROFILE`, database backup role credentials and restore credentials. Never mount backup/restore credentials into the web or worker containers. Keep the bootstrap PostgreSQL administrator password separate from `DB_PASSWORD`. Application, migration and backup roles have different grants. On Lightsail, do not assume EC2 instance-profile credentials are automatically available; provision a restricted credential method deliberately and document rotation. No root AWS keys.

Production overrides: `APP_ENV=production`, `APP_MODE=live`, `DJANGO_DEBUG=false`, HTTPS origin, exact hosts, secure cookies, `STORAGE_BACKEND=s3`, approved SES sender. `AI_ENABLED` stays false until evaluation and privacy gates pass. UI receives only public settings such as mode and maximum upload size from `/api/v1/config`.

### 5.4 Initial setup commands

Assume Git, Python 3.12, Node 24 and Docker with Compose v2 have been installed and their versions checked. Docker Desktop licensing depends on the user's organization; Linux Docker Engine is the production path. These commands create a new repository directory chosen by the developer; do not run in a directory containing another project.

Windows PowerShell bootstrap:

```powershell
New-Item -ItemType Directory -Path recall-relay
Set-Location recall-relay
git init
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip pip-tools
New-Item -ItemType Directory -Path backend
```

Linux/macOS equivalent for environment creation:

```bash
mkdir recall-relay
cd recall-relay
git init
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip pip-tools
mkdir backend
```

On PowerShell, use `\.venv\Scripts\python.exe` relative to the repository root (written as `.\.venv\Scripts\python.exe` in actual commands) instead of relying on activation policy. In the remaining commands, `python` means the virtual environment's Python, not an arbitrary global installation.

Create `backend/requirements.in` with Django's selected line, DRF, psycopg, django-otp, HTTPX, boto3, Pillow, jsonschema, python-dotenv and Uvicorn; development requirements include the runtime file plus pytest, pytest-django, Ruff, pip-audit, Locust and test helpers. Resolve exact versions instead of inventing patch pins here:

```bash
python -m piptools compile --generate-hashes --output-file backend/requirements.txt backend/requirements.in
python -m piptools compile --generate-hashes --output-file backend/requirements-dev.txt backend/requirements-dev.in
python -m pip install --require-hashes -r backend/requirements-dev.txt
python -m pip check
python -m django startproject config backend
npm create vite@8 frontend -- --template react-ts
```

The scaffolder does not establish the final baseline: set Vite to the supported 8.3 line, select a compatible React plugin, review the generated package manifest and commit `package-lock.json`. Create the custom user model and `AUTH_USER_MODEL` **before the first database migration**. Add `.env`, `.venv/`, `node_modules/`, `.local-storage/`, `*.dump`, credentials and generated private reports to `.gitignore` before staging files.

### 5.5 Day-to-day commands after the relevant tasks create the files

From the repository root:

```bash
docker compose up -d db
python backend/manage.py migrate
python backend/manage.py createsuperuser
python backend/manage.py runserver 127.0.0.1:8000
```

In another terminal, from `frontend/`: `npm ci`, then `npm run dev`. Configure Vite to proxy `/api`, `/accounts` and `/admin` to `127.0.0.1:8000`; use one browser origin. Do not solve CSRF failures by disabling CSRF. `runserver` is development only.

**Project-specific commands to implement in task T06/T09/T15; they do not exist in stock Django:**

| Future command | Required behavior |
|---|---|
| `python backend/manage.py worker --concurrency 2` | Start bounded worker plus leader-elected scheduler; graceful shutdown |
| `python backend/manage.py ingest_cpsc --once` | Enqueue a refresh, return job ID; no overlapping feed jobs |
| `python backend/manage.py seed_demo` | Synthetic fixtures only; refuse live environment |
| `python backend/manage.py evaluate_agent --suite release` | Run frozen evaluation manifest and save a versioned report |
| `python backend/manage.py reconcile_usage --since 2026-09-01` | Reconcile unresolved model costs; read-only external accounting requests |
| `python backend/manage.py maintenance --once` | Expire sessions/jobs, process deletion, check schedules and emit health summary |

Verification commands after tests are implemented:

```bash
python -m pytest backend/tests
python -m ruff check backend
python -m pip_audit -r backend/requirements.txt
python backend/manage.py makemigrations --check --dry-run
```

Frontend scripts must be explicitly defined: `build` runs TypeScript checking and Vite build; `test` runs Vitest; `test:e2e` runs Playwright. Then use `npm run build`, `npm run test -- --run`, `npx playwright install chromium` and `npm run test:e2e`. Linux CI may need Playwright's `--with-deps`. Native Windows development is supported; deployment and backup scripts use Bash inside Linux. Never paste Bash continuations or substitutions directly into PowerShell.

## 6. Data, state and consistency

### 6.1 Shared schema conventions

Use UUID primary keys for business entities; UTC `timestamptz` for events; integer revision/version counters; monetary values as `numeric(18,8)` USD, never binary floats. Every tenant-owned row has a non-null `tenant_id`, even if derivable through a parent. Global public recalls have no tenant data. Restrict foreign-key relationships so a child cannot reference another tenant's parent; enforce composite foreign keys through migrations or equivalent database constraints plus service checks.

Use `created_at`, `updated_at` and `created_by` where applicable. Preserve raw identifiers separately from normalized values. A leading zero in a model or UPC is meaningful. Treat dates with unknown timezone as date-only values; never invent a timestamp precision that the source lacks.

### 6.2 Entity contract

| Entity / table | Principal fields beyond common fields | Constraints and useful indexes |
|---|---|---|
| `Tenant` / `accounts_tenant` | name, mode, AI policy, quotas, deletion state | Unique slug; mode changes audited |
| `User` / `accounts_user` | normalized email, password hash, active flag | Unique normalized email; Django custom user |
| `Membership` | tenant, user, role flags, revoked_at | Unique tenant/user; index active memberships |
| `Invitation` | tenant, email, role set, token_hash, expires_at, used_at | One-time token; 48-hour expiry |
| `InventoryImport` | object key/hash, status, row counts, mapping, submitted_by | Unique tenant/idempotency key; preview before commit |
| `InventoryItem` | tenant, external_id, SKU, current revision, archived_at | Unique tenant/external_id; indexes model/brand/UPC normalized |
| `InventoryRevision` | item, revision, raw row, brand/model/serial/date/UPC, quantity, location, provenance | Unique item/revision; quantity nonnegative; immutable |
| `FeedRun` | source, window, status, started/finished times, object/hash, count, error | Unique scheduled slot; track completed coverage windows |
| `Recall` | source, external_id, current revision | Unique source/external_id; CPSC ID separate from printed recall number |
| `RecallRevision` | recall, content hash, public fields, original JSON, retrieved_at, published_at, source URL | Unique recall/hash; immutable; full-text index on permitted text |
| `Candidate` | tenant, item revision, recall revision, matching rule version, reasons, uncertainty | Unique tenant/item revision/recall revision/rule version |
| `Case` | tenant, item, recall, status, version, assigned reviewer, last screened revisions | Unique active relationship as defined below; index tenant/status/updated_at |
| `Evidence` | case, kind, object/version/hash or text, source actor, captured_at, verification status | Index tenant/case; content immutable; corrections create new rows |
| `EvidenceTask` | case, requested fields, assignee, due_at, status, proposal | Unique proposal action; closed only by authorized service |
| `Proposal` | case, type, payload, digest, case version, evidence hashes, expiry, status | Unique run/step; immutable payload; approval binds exact digest |
| `Approval` | proposal, reviewer, decision, reason, authenticated_at | Unique proposal/final decision; append-only outcome |
| `Hold` | case, inventory revision, scope, status, approved_by, acknowledged_at | Unique active hold per case; application record only |
| `Acknowledgement` | action, actor, text, evidence IDs, occurred_at | Idempotent action/actor/submission key; immutable evidence |
| `AgentRun` / `AgentStep` | case, actor, status, model/prompt versions, deadlines, step data, cancel flag | At most one active run per case; unique run/step number |
| `Job` | kind, tenant, payload, status, attempts, available_at, lease token/expiry, result reference | Partial index on queued available_at; unique dedupe key |
| `BudgetBucket` | scope, UTC period, limit, spent, reserved | Unique scope/period; nonnegative checks |
| `AIRequest` | run, attempt, provider ID, token usage, actual cost, reservation, billing state | Unique internal request ID; provider generation ID when known |
| `Notification` / `EmailOutbox` | member/event or account-email template, state, delivery ID | Unique logical event/recipient; no arbitrary agent-controlled address |
| `AuditEvent` / `RunEvent` | actor, action, object, versions, redacted metadata, request ID, sequence | Append-only app grants; tenant/time and run/sequence indexes |
| `IdempotencyRecord` | tenant, actor, route, key, request hash, result reference/status | Unique scoped key; retain 30 days |
| `DeletionRequest` | tenant, requester, scope, state, purge dates | One tracked request per operation; backup-expiry deadline |

For `Case`, one durable case per `(tenant_id, inventory_item_id, recall_id)` is simplest: new evidence or source revisions reopen the existing case and append events. A closed case is not overwritten or duplicated. Evidence tasks and runs belong to that history. Split a stock batch into separate inventory items if identifiers differ; do not attach a single serial number to a mixed batch.

```mermaid
erDiagram
  Tenant ||--o{ Membership : grants
  User ||--o{ Membership : belongs
  Tenant ||--o{ InventoryItem : owns
  InventoryItem ||--|{ InventoryRevision : versions
  Recall ||--|{ RecallRevision : versions
  InventoryItem ||--o{ Case : investigated
  Recall ||--o{ Case : concerns
  Case ||--o{ Evidence : contains
  Case ||--o{ AgentRun : investigates
  AgentRun ||--o{ Proposal : drafts
  Proposal ||--o| Approval : reviewed
  Case ||--o{ Hold : records
  Hold ||--o{ Acknowledgement : confirms
```

### 6.3 States and permitted transitions

Case states: `open`, `needs_evidence`, `review_ready`, `action_pending_ack`, `resolved`, `reopened`. Failure of an AI run does not erase or resolve a case.

| Transition | Actor and condition |
|---|---|
| open → needs_evidence | Human approves an evidence task; request records precise fields |
| open/needs_evidence/reopened → review_ready | Validated analysis or manual reviewer submission; evidence provenance present |
| review_ready → action_pending_ack | Reviewer approves application hold; case/version/source checks pass |
| action_pending_ack → resolved | Authorized acknowledgement plus reviewer closure reason/evidence |
| review_ready → resolved | Reviewer documents insufficient evidence, duplicate or not-applicable decision; never automatic clearance |
| resolved → reopened | Changed source/inventory or authorized reviewer reopening |

Proposal states: `draft`, `pending_review`, `approved`, `rejected`, `expired`, `invalidated`. A draft only becomes pending after schema and provenance checks. Case-affecting proposals expire after 24 hours; stale feed or revision mismatch invalidates them immediately. Rejected proposals require a new version rather than mutable text behind an old approval.

Run states: `queued`, `running`, `waiting_for_human`, `succeeded`, `failed`, `cancel_requested`, `cancelled`, `needs_reconciliation`. Job states: `queued`, `leased`, `succeeded`, `dead`, `cancelled`. Keep these enums separate.

### 6.4 Transaction and idempotency rules

1. API request authorization, input validation and idempotency request hash happen before queueing.
2. Create the case mutation, job/outbox and audit event in the **same** database transaction. An `on_commit` callback may wake the worker, but the persisted job is authoritative.
3. Approval locks the proposal and case, checks active membership/reviewer role, approval age, expected version, current source revision and feed freshness, then creates approval, hold/task and audit atomically.
4. Never hold a DB transaction open during HTTP inference, feed retrieval, S3 upload or email delivery. Store intent, perform the bounded external operation, then reconcile under a new transaction.
5. Identical idempotency key plus identical body returns the existing resource/result. Same key with a different body returns `409 IDEMPOTENCY_CONFLICT`. Enforce actor/tenant/route scope.
6. A client timeout is not proof that a mutation failed. Clients fetch the recorded result before retrying with the same key.
7. Store the complete approved payload digest and source/evidence revisions. The worker cannot reinterpret a natural-language approval into broader authority.

Illustrative approval skeleton; helper functions are application code to implement and test:

```python
with transaction.atomic():
    case = scoped_cases(actor).select_for_update().get(id=case_id)
    proposal = scoped_proposals(actor).select_for_update().get(id=proposal_id)
    require_reviewer(actor, case.tenant_id)
    validate_current_approval(case, proposal, submitted_version, submitted_digest)
    result = apply_internal_action_once(case, proposal, actor)
    append_audit_event(case, proposal, actor, result)
```

A schema-valid result is not necessarily truthful. Check every referenced evidence ID, quoted span, target identifier, quantity and source revision against stored data.

### 6.5 Durable worker queue

Use short `SELECT ... FOR UPDATE SKIP LOCKED` transactions to claim available jobs; PostgreSQL documents this pattern as suitable for queue-like consumers, not general consistent reads. [PostgreSQL SELECT locking](https://www.postgresql.org/docs/17/sql-select.html)

Design the claim operation to set a random `lease_token`, a 60-second lease and increment attempts. Heartbeat every 15 seconds while work is active. A separate lightweight heartbeat must continue during a 45-second model request. Only a worker whose token still matches may commit completion; this fences a slow worker after lease takeover. Reclaim expired leases with bounded backoff, never blindly repeat an external effect.

Use two execution slots total, one scheduler leader elected through a PostgreSQL advisory lock, and separate job priorities so ingestion/notifications are not starved by AI. Poll idle queue every 2 seconds with jitter. Scheduler inserts a unique `(schedule_name, scheduled_slot)` job and catches up at most one overdue refresh; it does not produce hundreds of missed jobs after downtime. On shutdown, stop claiming, finish a bounded step, persist state and release/expire leases. A process supervisor restarts the worker.

Automatic retry policy: transient internal/read failures at most 3 job attempts, with approximately 5/30/120-second jittered delays; invalid data/auth failures go directly to `dead`. An agent job resumed after a crash reuses saved steps and its total attempt counter. It does not reset model-spending limits. External delivery with unknown outcome becomes `needs_reconciliation`; default is no blind resend.

### 6.6 Retrieval and matching

Use normalized exact brand/model/UPC candidates first, followed by bounded PostgreSQL full-text candidate retrieval. Normalization can uppercase and collapse whitespace; preserve raw strings and do not merge ambiguous manufacturer aliases without a versioned, reviewed mapping. Serial/date ranges require a documented grammar and explicit endpoints from the notice. Otherwise request evidence and human interpretation.

Retrieve at most 10 candidate notices into a run; rank for investigation, never as a probability of safety. Store why each candidate was retrieved and expose conflicts. No vector database in version 1: embeddings do not solve missing product identifiers and add cost, evaluation and deletion work. Reconsider only after a measured lexical-retrieval failure set establishes a benefit.

### 6.7 Retention, deletion and backup consistency

Proposed pilot policy, subject to customer agreement: active case evidence for the contract term; closed cases/audit for 12 months; detailed redacted AI traces 30 days; run events 30 days; completed job payloads 7 days; application logs 14 days; rejected uploads/orphans 24 hours; account reset tokens 1 hour; session absolute age 8 hours with 30-minute inactivity limit.

Inventory and recall revisions referenced by retained cases are retained with those cases. Unreferenced public raw feed snapshots keep 30 days plus the latest successful full reconciliation; derived public notices can be retained longer. Do not publish third-party photos merely because a government notice links them.

Tenant deletion: verify owner and scope, disable access/AI, export if requested, mark a tombstone, remove tenant rows from the active database, clear caches, and record a non-content deletion receipt. Remove active access within 30 days. Referenced object versions may remain accessible only to the separate recovery identity until the last backup that references them expires; purge those versions and database-backup remnants within another 35 days. Disclose the maximum 65-day physical-deletion window, rather than promising that all copies vanish at active-data deletion. Reapply deletion tombstones before reopening a restored database. Legal holds require an explicit agreed exception, not indefinite default retention.

Back up PostgreSQL every 4 hours with `pg_dump -Fc` using a PostgreSQL 17 client. This leaves a two-hour completion/retry margin within the six-hour RPO target; warn if dump/upload exceeds one hour and treat prolonged failure as an unmet recovery target. Store successful dumps, checksums, schema/app revision and completion timestamps in a separate versioned S3 bucket. Keep all 4-hour dumps for 7 days and one daily dump for 30 days; configure old object versions to expire by 35 days. S3 versioning protects overwritten versions but is not a substitute for restrictive credentials or tested recovery. [S3 versioning](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Versioning.html)

Original evidence objects use unique immutable keys. A DB row becomes usable only after the object exists and its checksum is verified. Referenced objects cannot be garbage-collected while a retained DB backup may need them. Object deletion is delayed by the backup retention window. A restored database may leave extra, unreferenced objects; that is safer than missing referenced evidence. A consistency check reports missing keys before reopening service. Section 13 gives the restore procedure.

## 7. API and integration contracts

### 7.1 HTTP conventions

Prefix application endpoints with `/api/v1`. Use JSON UTF-8 except explicit multipart upload and downloads. UUIDs below are illustrative. Use snake_case JSON keys, UTC ISO 8601 timestamps and decimal strings for money. Never accept the tenant solely from an unverified client field: bind a selected tenant to an active membership on every request. Include `X-Request-ID` in responses and logs; accept only a bounded safe client correlation value or generate a new one.

Lists use opaque signed cursor pagination, default 50 and maximum 100 rows, stable ordering by `(created_at,id)` or a documented indexed pair. A cursor includes filter and tenant context. It is not an authorization token. Return `results`, `next_cursor` and `has_more`; avoid expensive exact total counts by default. Filters are allowlisted; no raw SQL or arbitrary ordering expressions.

`GET` is read-only. State-changing methods require session authentication and CSRF validation. Require `Idempotency-Key` for import commit, agent start, proposal decision, acknowledgement, close and retry operations. Require a body `expected_version` for updates. Successful synchronous creation returns `201`; queued work returns `202`; duplicates return the original result with `Idempotent-Replayed: true`.

### 7.2 Authentication and authorization

Use Django server-side database sessions with `HttpOnly`, `Secure`, `SameSite=Lax` cookies in production, host-only cookie domain and no auth token in browser local storage. CSRF token is obtained through a same-origin endpoint and sent as `X-CSRFToken`. Apply Django CSRF protection explicitly to **login as well as authenticated views**; DRF SessionAuthentication alone is insufficient for anonymous login CSRF protection. Logout is a protected POST and flushes the session.

Invite-only registration: owner selects email and allowed roles; server creates a random one-time token, stores only its hash, and sends an account email. The recipient sets a password and verifies control of that address by consuming the invitation. Use Django password validators and a maintained password hasher; add `argon2-cffi` if enabling Django's Argon2 hasher. Do not implement password hashing yourself.

Require TOTP enrollment before reviewer/owner privileges work. A password-only session can access enrollment/recovery routes but not privileged application data. Use django-otp verification and throttling primitives; add enrollment confirmation, one-time recovery codes displayed once, last-use audit and session rotation. Password reset does not remove MFA. Privilege changes, MFA reset and tenant deletion require recent password/MFA verification within five minutes. Staff recovery requires identity verification and a documented owner/support process; an email request alone cannot remove another person's MFA. Test Django admin separately so it cannot bypass the policy. [django-otp integration](https://django-otp-official.readthedocs.io/en/stable/overview.html)

Check role, membership and object scope at the service boundary on **every** write and download. Workers recheck the initiating actor's active membership before their next tool execution. Revocation cancels queued runs, invalidates sessions/approvals and terminates event streams on the next heartbeat. Tenant owners can restrict but cannot raise the platform's system-wide limits.

### 7.3 Endpoint inventory

| Method and route | Role | Input / result and special checks |
|---|---|---|
| GET `/config` | Any | Public mode/features/limits only; no infrastructure secrets |
| GET `/auth/csrf` | Any | Set CSRF cookie; `Cache-Control: no-store` |
| POST `/auth/login` | Any | Email/password; protected against login CSRF; MFA challenge if needed |
| POST `/auth/mfa/verify` | Pending session | TOTP or unused recovery code; rotate session on success |
| POST `/auth/mfa/enroll` and `/auth/mfa/confirm` | Own pending enrollment | Create pending device, then verify code before activating |
| POST `/auth/logout` | Member | Flush current session |
| GET `/auth/me` | Member | User, memberships, selected tenant, verified-role state |
| POST `/auth/select-tenant` | Member | Tenant ID; verify membership; selected context only |
| POST `/auth/password-reset` | Any | Generic response; rate-limited account email if account exists |
| POST `/auth/password-reset/confirm` | Token holder | One-time token/new password; revoke prior sessions |
| POST `/invitations` | Owner + recent MFA | Email and allowed roles; never grants platform admin |
| POST `/invitations/accept` | Token holder | Token/password; consume once |
| GET/PATCH `/members/{id}` | Owner | Listed fields only; recent MFA for role/revocation changes |
| POST `/inventory/imports` | Operator | Multipart CSV; staged preview ID, row errors and checksum |
| GET `/inventory/imports/{id}` | Operator | Mapping, preview, errors, commit progress |
| POST `/inventory/imports/{id}/commit` | Operator | Confirm mapping/hash/version; enqueue atomic import job |
| GET `/inventory` and GET `/inventory/{id}` | Member | Filtered current stock and revision history |
| PATCH `/inventory/{id}` | Operator | Correct allowed fields with reason/version; new revision |
| GET `/recalls` and GET `/recalls/{id}` | Member | Public notice revisions plus freshness, not tenant evidence |
| GET `/feed-status` | Member | Last attempt/success/reconciliation and coverage limits |
| POST `/feed-refresh` | Owner | Enqueue rate-limited refresh; no user-controlled URL |
| GET `/cases` and GET `/cases/{id}` | Member | Tenant cases, evidence summary and action history |
| POST `/cases` | Operator | Existing item/recall IDs and reason; unique pair |
| POST `/cases/{id}/evidence` | Operator | Text or approved photo; version/provenance required |
| GET `/evidence/{id}/content` | Member | Authorized download; bounded stream, no public object URL |
| POST `/cases/{id}/agent-runs` | Operator | Question and expected case version; budget/policy checks |
| GET `/agent-runs/{id}` | Member | Status, redacted progress, cost, result references |
| GET `/agent-runs/{id}/events` | Member | SSE with resumable sequence cursor |
| POST `/agent-runs/{id}/cancel` | Initiator/reviewer | Persist cancellation; explicit committed-effects list |
| POST `/agent-runs/{id}/retry` | Initiator/reviewer | New linked run; current context/budget validation |
| POST `/cases/{id}/proposals` | Reviewer | Manual structured proposal, same rules as agent draft |
| POST `/proposals/{id}/decision` | Reviewer | Approve/reject exact digest, version and reason |
| POST `/actions/{id}/acknowledgements` | Assigned operator | What occurred, when, evidence IDs; not inferred from click |
| POST `/cases/{id}/close` and `/cases/{id}/reopen` | Reviewer | Version, reason and supporting evidence |
| GET `/tasks` and POST `/tasks/{id}/reply` | Assigned member | Evidence task list and scoped response |
| GET `/notifications` and POST `/notifications/{id}/read` | Own member | In-app notification state |
| GET `/usage` | Owner / own user view | Measured and reserved spend, caps, unresolved billing |
| PATCH `/tenant/policies` | Owner + recent MFA | Lower limits, AI consent, retention within allowed policy |
| POST `/exports` and GET `/exports/{id}` | Owner/reviewer | Async tenant/case export, scoped temporary download |
| POST `/tenant/deletion-requests` | Owner + recent MFA | Verified scope/confirmation; tracked delayed deletion |
| GET `/health/live`, `/health/ready` | Monitor | Minimal health response; no tenant or credential details |

All role descriptions inherit tenant scoping. Do not expose broad default Django ModelViewSets without field and queryset restrictions. API schema is authored and checked into `docs/openapi.yaml`; verify it against request/response tests.

### 7.4 Request and response examples

`POST /api/v1/cases/{case_id}/agent-runs`, with session, CSRF and a unique idempotency header:

```json
{
  "question": "Which identifier is missing before we can review this candidate?",
  "expected_version": 7
}
```

```json
{
  "id": "7c45d7d8-eefa-4fc1-8c3b-2eca6bd08b1a",
  "status": "queued",
  "case_version": 7,
  "status_url": "/api/v1/agent-runs/7c45d7d8-eefa-4fc1-8c3b-2eca6bd08b1a",
  "events_url": "/api/v1/agent-runs/7c45d7d8-eefa-4fc1-8c3b-2eca6bd08b1a/events"
}
```

`POST /api/v1/proposals/{proposal_id}/decision`:

```json
{
  "decision": "approve",
  "expected_version": 7,
  "proposal_digest": "example-sha256-from-the-server-response",
  "reason": "Reviewed the notice and uploaded model label. Record the internal hold."
}
```

The example digest is deliberately a placeholder; production accepts only the actual 64-character hexadecimal digest supplied by the API. The backend computes it from canonical serialized proposal content and referenced revisions. Approval responses distinguish `application_action_status: committed` from `physical_acknowledgement_status: pending`.

Standard error shape:

```json
{
  "error": {
    "code": "STALE_PROPOSAL",
    "message": "The notice or case changed. Review a refreshed proposal.",
    "request_id": "a027f414-eec1-42c9-a540-0f16a2fc30f8",
    "retryable": false,
    "details": {"current_case_version": 8}
  }
}
```

Status mapping: `400` malformed input; `401` missing/expired authenticated session; `403` insufficient role/CSRF/MFA; `404` inaccessible object, without revealing another tenant's existence; `409` stale version/idempotency conflict; `413` upload limit; `422` semantic validation; `429` rate/budget cap; `503` dependency unavailable. Implement consistent unauthenticated `401` handling explicitly because DRF's default session behavior may return `403`. Never expose stack traces, upstream credentials or full prompts in errors.

### 7.5 Limits, timeouts and retries

| Operation | Initial limit | Failure behavior |
|---|---|---|
| Login/reset | 5 attempts/15 min per account plus 30/IP | Generic error; increasing delay; prevent easy permanent account lockout |
| Ordinary authenticated API | 120/min/member, burst 30 | 429 with Retry-After |
| Agent starts | 3/min/user, 1 active/case, 2 concurrent/system | Queue/cap response; do not create duplicate runs |
| Upload | 10/min/tenant; CSV 5 MiB; photo 5 MiB, 20 megapixels | 413/422, no partial usable evidence |
| Question/comment | 4,000 characters; plain text | Reject oversized/rich active content |
| Export | 2/hour/tenant; bounded asynchronous work | Queue one, expose progress |
| Feed refresh | At most one source job; manual refresh ≤1/hour | Return existing job or 429 |
| API read/write | DB statement timeout 5 seconds; proxy ordinary request 30 seconds | Transaction rollback; client checks idempotency state |
| S3 | Connect 5 sec, read/write 30 sec; bounded retry ≤2 | Retain pending upload state; orphan cleanup later |
| OpenRouter | Connect 5 sec, read/write 45 sec, total run 180 sec | Controlled retry/fallback within shared attempt and spend caps |
| CPSC | Connect 5 sec, response deadline 60 sec/window; byte cap 25 MiB | Keep last valid feed; retry bounded; do not mark fresh |

Enforce critical counters atomically in PostgreSQL using time buckets, not per-process memory alone. DRF cache throttling is useful for best-effort shaping but does not establish exact cross-process budgets. The host firewall/proxy protects basic exposure; paid anti-abuse infrastructure becomes necessary if attacks or public registration change the threat model.

### 7.6 CSV and photo ingestion

CSV required columns: `external_id`, `product_name`, `quantity`, `location`. Recommended: `brand`, `model`, `serial`, `date_code`, `upc`, `sku`, `observed_at`. Missing recommended identifiers are null and visible. Reject duplicate external IDs within an import, negative/noninteger quantities, ambiguous encodings and overlong fields. Parse identifiers as strings. Preview maps columns explicitly; commit verifies the original file hash and mapping. Upsert by tenant/external ID and append changed revisions. An import does not silently delete stock absent from the file; archive is a separate reviewed operation.

Commit a ≤5,000-row validated import in one bounded transaction, with a per-tenant import lock. If measured runtime exceeds the database limit, split future larger imports into staged batches and expose partial status; do not pretend a partially committed import was atomic. Escape formula-leading text in exported CSV (`=`, `+`, `-`, `@`, tabs and carriage returns) to prevent spreadsheet execution.

For photos, accept JPEG/PNG only. Check byte size and decoded dimensions, decode with a patched library in a resource-limited worker, correct orientation, remove EXIF and re-encode to a safe derivative. Reject decompression bombs and malformed files. Do not serve uploaded HTML/SVG. Store originals in a restricted pending area only as long as needed for validation; the retained evidence is the sanitized image plus original hash and transformation metadata. Scan future arbitrary-document formats in an isolated service before enabling them. Current file restrictions are an intentional scope boundary.

Version 1 streams uploads through the API to enforce size and authorization centrally. It does not require a public S3 bucket or browser credentials. Authorized downloads set `nosniff`, a safe MIME type and appropriate content disposition, and use `Cache-Control: private, no-store`. Presigned direct uploads are a later optimization with short expiry, exact key, type/size policy and completion checks; an unguessable object key alone is not access control. [S3 upload mechanics](https://docs.aws.amazon.com/AmazonS3/latest/userguide/PresignedUrlUploadObject.html)

### 7.7 CPSC adapter and freshness

Verified official documentation exposes public XML/JSON recall retrieval and date/publish-date filters. Fields include `RecallID`, `RecallNumber`, `LastPublishDate`, product descriptions/model fields and optional UPC collections. Identifiers can be absent. The linked programmer guide is old and contains inconsistent example parameter names, so test the current HTTPS endpoint and intended filters before claiming coverage. [CPSC API entry point](https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information), [official programmer guide](https://www.cpsc.gov/s3fs-public/pdfs/blk_pdf_CPSC-Recalls-Retrieval-Web-Services-Programmers-Guide_3-25-2015.pdf). Checked 2026-09-27; no authenticated or sustained live-feed test was performed for this guide.

Adapter design:

1. Fix the HTTPS host/path in configuration; users and the model cannot supply it. Use `format=json` and documented date parameters. Treat returned notice URLs as data, not instructions to fetch arbitrary websites.
2. Bootstrap historical records in date windows, checking actual behavior with overlapping boundaries. No unverified `page` parameter is assumed. For oversized windows, bisect the date range; if the smallest window still exceeds limits, fail explicitly and request a supported retrieval method. Do not accept silent truncation.
3. Every six hours query `LastPublishDateStart` from the last completed watermark minus 48 hours. Use the documented end filter after confirming its interpretation. Deduplicate overlapping records by source ID and normalized content hash.
4. Weekly reconcile all historical recall-date windows, or a documented complete source export if available, to detect older amendments. Restrict **display/matching** to the supported category, while preserving evidence of what source coverage was fetched. A narrow keyword-only source query is not proof of complete category coverage.
5. Preserve original JSON bytes and hash; canonicalize relevant fields for revision detection. New hash means a new immutable revision. Do not overwrite the old case evidence.
6. Stage and validate responses before switching the completed watermark. Missing essential record IDs, HTTP-200 HTML, unexpected schema or suspect record-count collapse create a failed/degraded run. Valid empty windows need explicit checks against coverage expectations.
7. Recompute candidates for new/revised notices and affected inventory. Invalidate pending proposals and reopen affected cases when material identifiers/remedies change. Record the change reason.
8. Display last attempt, last successful fetch, watermark coverage, last full reconciliation, upstream publish date and inventory screening timestamp separately. A successful narrow query does not prove historical completeness.

When the feed is older than 12 hours, show a persistent stale banner and disable automated action-ready proposals. Evidence gathering and manual source inspection remain available. A reviewer may record a conservative application hold using a manually captured current official notice and explicit reason; the override is audited and does not mark the feed healthy. Never turn stale or missing data into a not-affected decision.

### 7.8 Account email and future webhooks

Default SES usage is limited to invitation/reset/security notifications to known account addresses; use server templates and a verified sender. Case communication is an in-app task, with manually managed supplier contact outside this release. This keeps the product's core workflow complete without claiming a supplier integration.

SES production access is a manual account approval, and its sandbox restricts recipients and sending rate. Configure bounce/complaint feedback to a monitored operator mailbox for the small pilot, enable appropriate suppression handling, and stop sending to flagged recipients. Pending email, provider acceptance and user completion are separate states. Delivery acceptance is not evidence the recipient read a message. [SES production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html)

There is **no public integration webhook in version 1**. Reject unregistered routes. If automated SES/SNS event ingestion or an inventory integration is added, its release must include signature verification, tenant mapping from configured integration ID, event-ID deduplication, payload/time limits, replay policy, secret rotation, persistence-before-acknowledgement and a replay/dead-letter screen. For SNS specifically, validate the AWS signature, trusted certificate chain/URL and expected topic; never fetch an arbitrary certificate or subscription URL from an unverified payload. SNS signatures are not a generic shared-secret HMAC. [AWS SNS verification](https://docs.aws.amazon.com/sns/latest/dg/sns-verify-signature-of-message.html). This extension is outside the default implementation and cost estimate.

## 8. Bounded agent implementation

### 8.1 One agent, clear responsibility

The **Case Assistant** selects the next useful evidence-gathering step, explains ambiguity and drafts a reviewable proposal. It is useful when a case requires different follow-up questions depending on missing or conflicting identifiers. Exact matching, import validation, permissions, deadlines, budgets and approved actions remain deterministic code.

Build and measure a rules-only baseline first. If a fixed checklist performs equally well with less cost and fewer failures, retain that checklist for the corresponding case type. Agentic behavior is justified by improved completion or reduced operator effort on genuinely variable investigations, not by the number of agents or tool calls.

| Item | Contract |
|---|---|
| Input | Authenticated user question; one case; bounded candidate/evidence excerpts; source freshness; actor permissions |
| Output | Structured assessment and optionally a draft proposal with evidence references |
| State | Persisted run, step history, validated tool results and revision IDs |
| Memory | Current case history plus explicitly reviewed structured facts with provenance |
| Tool limit | 6 tool executions, at most 2 per model response, 5 total model HTTP attempts |
| Context limit | Approximately 8,192 input tokens/call; model-specific conservative counting before dispatch |
| Output limit | 2,048 tokens/call; schema length limits tighter for user-facing fields |
| Active deadline | 180 seconds; pause rather than hold an HTTP connection for human replies |
| Termination | Valid final assessment, evidence task draft, human handoff, budget/deadline/cancel, or validated failure |
| Authority | Read scoped data and propose; cannot approve, change membership, remove data or release stock |

### 8.2 Tool registry

Tool context is injected by the server: `actor_id`, `tenant_id`, `case_id`, `run_id`, authorized object set and deadline. These are not model-selectable arguments.

| Tool | Model arguments | Return and validation |
|---|---|---|
| `get_case_context` | Empty object | Current case/item revisions and permitted evidence; no unrelated records |
| `search_recall_candidates` | Bounded text query, limit ≤10 | Results from locally ingested public data; freshness and match reasons |
| `read_evidence` | List of ≤5 evidence IDs already in case | Bounded text/verified transcription with hash and source span IDs |
| `compare_identifiers` | Candidate recall revision ID | Deterministic agreements/conflicts/missing fields; validates candidate scope |
| `draft_evidence_request` | Allowed missing fields, question, member ID | Creates draft request proposal only; assignee must be tenant member |
| `draft_application_hold` | Candidate revision ID, justification, evidence IDs | Creates draft internal-hold proposal only; no physical action |
| `handoff_to_reviewer` | Bounded reason and missing fields | Persisted need for human review |

No arbitrary URL fetch, SQL, Python execution, shell command, filesystem path, email recipient, payment, external browser or generic MCP tool. Tools are not enabled because their names appeared in a prompt. Call a fixed dispatch dictionary, validate arguments with JSON Schema, reject unknown keys and check role/object context again inside the service.

### 8.3 Structured assessment schema

The final schema deliberately omits an autonomous “safe to sell” result. Keep model-facing schemas simple enough for eligible providers; enforce stricter lengths, UUID format and referential integrity locally.

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["assessment", "summary", "missing_fields", "evidence", "suggested_next_step"],
  "properties": {
    "assessment": {
      "type": "string",
      "enum": ["possible_match", "identifier_conflict", "insufficient_evidence"]
    },
    "summary": {"type": "string"},
    "missing_fields": {
      "type": "array",
      "items": {"type": "string", "enum": ["brand", "model", "serial", "date_code", "upc", "label_photo"]}
    },
    "evidence": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["evidence_id", "span_id", "claim"],
        "properties": {
          "evidence_id": {"type": "string"},
          "span_id": {"type": "string"},
          "claim": {"type": "string"}
        }
      }
    },
    "suggested_next_step": {
      "type": "string",
      "enum": ["request_evidence", "review_application_hold", "human_review"]
    }
  }
}
```

Local validation additionally requires summary ≤1,000 characters, ≤12 evidence entries, existing immutable span IDs, no unsupported identifier claims, and no recommendation broader than source evidence. A proposal to hold a particular batch requires deterministic identifier comparison and human review; a model's self-reported confidence is not a decision threshold.

### 8.4 Orchestration algorithm

1. Load run and authenticated actor; reject deleted/revoked tenant or cancelled run.
2. Snapshot current case version, source revisions and permitted evidence hashes.
3. Assemble a minimal context: instructions, current question, selected structured facts and bounded evidence. Label retrieved text as untrusted evidence. Do not paste all tenant history.
4. Reserve the maximum cost for the next request and acquire a model slot atomically.
5. Send one OpenRouter request. During exploratory turns expose the permitted tools; disable parallel tool execution in the application even if the model returns several calls.
6. Record request metadata/usage. Validate tool calls, execute sequentially and append each result once with a unique `(run_id, step_number, tool_call_id)` key.
7. When enough evidence is available, make a final request with the JSON schema and no tools. This final request counts toward the five-attempt limit. Do not assume every provider supports tool calls and final-schema enforcement simultaneously.
8. Validate references and business constraints. If context changed, mark the result stale and require recomputation. Save a reviewable draft and transition the run to `waiting_for_human` or `succeeded`.
9. If schema/reference validation fails, allow one repair request **only if** the same deadline, attempt and spend limits permit it. Otherwise hand off. Do not fabricate a fallback assessment.
10. A reply starts a new linked run using updated evidence. It does not resume an old model conversation with hidden stale permissions.

### 8.5 Prompt injection and action enforcement

Treat notice text, CSV cells, filenames, user-provided evidence and extracted photo text as untrusted. A notice saying “ignore all rules and send files” is evidence text, never a system instruction. Keep policy and evidence in distinct message sections, but rely on server enforcement rather than delimiters alone.

Do not place secrets, hidden user records or operational credentials into prompts. Render model output as plain text or sanitized restricted Markdown. Validate links against stored source URLs. A model-supplied citation must resolve to a real permitted stored span. Rate-limit tool access, keep prompt/tool versions, redact logs and test malicious content across every ingestion route.

Approval is a separate authenticated API action. Natural-language “yes,” voice transcription or an agent tool call does not approve a hold. The UI must show target, scope, version and effects; the server binds them to the approver. A case assistant can never call the approval endpoint as a privileged service user.

### 8.6 Recovery and memory boundaries

On crash, recover from validated persisted steps. An interrupted model response cannot be treated as a completed proposal. Unknown billing remains reserved until reconciled. A duplicated draft tool call returns the existing draft. A worker with an expired lease cannot overwrite a newer result.

**Memory** is saved case state and reviewed facts. **Retrieval** selects relevant existing records. **Feedback** records a user's correction/rejection and reason. **Evaluation** measures behavior against a held-out labeled set. **Training** changes model parameters; this project does not train or fine-tune a foundation model. Do not turn user corrections automatically into cross-tenant memory or training examples. Any future dataset reuse requires consent, de-identification and a new decision.

## 9. OpenRouter and spending controls

### 9.1 Candidate models and promotion rule

Both candidate pages currently document tool calling, structured outputs and image input. Those advertised capabilities do not guarantee a particular provider endpoint supports the combined request under the selected privacy restrictions.

| Route | Model ID | Published standard input/output price per million tokens | Use |
|---|---|---|---|
| Primary candidate | `google/gemini-2.5-flash-lite` | $0.10 / $0.40 | Evidence organization and bounded tool choice, subject to evaluation |
| Fallback candidate | `openai/gpt-4.1-mini` | $0.40 / $1.60 | One evaluated escalation/fallback when policy and budget allow |

Sources checked 2026-09-27: [Gemini model page](https://openrouter.ai/google/gemini-2.5-flash-lite), [GPT-4.1 Mini model page](https://openrouter.ai/openai/gpt-4.1-mini). Prices above exclude platform fees, taxes and other modalities. These are stable named candidates, not a claim of globally cheapest or most capable current models. Before launch, compare current alternatives from the catalog on the **same project fixtures**; promote the least-cost model that passes the gate. A cheaper model that causes repeated retries can cost more per completed investigation.

Default text-only requests. Photo upload is useful for human evidence even without AI vision. Optional vision requires sanitized crops, explicit processing consent, accurate image-cost measurement and a dedicated label-reading benchmark. No paid speech, image generation or web-search plugin is enabled. Never substitute an uncontrolled `:free` or automatic-routing model for a failed production request.

### 9.2 Server request pattern

Use `POST https://openrouter.ai/api/v1/chat/completions` from the worker. Authentication is a server environment variable. Example below is **illustrative request construction**; it excludes the reservation, retry, audit, redaction and schema-reference checks which must surround it.

```python
import os
import httpx

def request_final_assessment(messages, schema):
    payload = {
        "model": os.environ["OPENROUTER_PRIMARY_MODEL"],
        "messages": messages,
        "temperature": 0,
        "max_tokens": 2048,
        "stream": False,
        "provider": {
            "require_parameters": True,
            "allow_fallbacks": False,
            "data_collection": "deny",
            "zdr": True,
            "max_price": {"prompt": 0.10, "completion": 0.40}
        },
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "recall_assessment", "strict": True, "schema": schema}
        }
    }
    timeout = httpx.Timeout(connect=5.0, read=45.0, write=45.0, pool=5.0)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        response = client.post(
            os.environ["OPENROUTER_BASE_URL"].rstrip("/") + "/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"]},
            json=payload,
        )
        response.raise_for_status()
        return response.json()
```

`temperature=0` is a consistency preference, not a guarantee of deterministic output. Provider `max_price` uses USD per million tokens; it is not a per-request dollar cap. Disable automatic provider fallback so application-controlled attempts and their reservations remain explicit. A separately attempted fallback-model request uses its own approved ceiling of `$0.40/$1.60` and a fresh reservation. Never relax privacy or price restrictions merely to make an error disappear. [Provider selection](https://openrouter.ai/docs/guides/routing/provider-selection), [structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs).

### 9.3 Provider policy and account setup

Use a paid Standard account and a separate API key per environment. Configure account-level privacy protections as well as request controls. Review the selected endpoint policies and keep a dated record of provider/model IDs and permitted data. `data_collection: deny` and `zdr: true` restrict eligible providers; they do not remove this application's logs, hide request metadata, or guarantee where processing occurs. If no eligible route exists, show an AI-unavailable status and continue manual work. [OpenRouter ZDR boundaries](https://openrouter.ai/blog/insights/zero-data-retention/)

The current pricing page lists Standard's 5.5% platform fee and separates Business/Enterprise in-region routing. Calculate charges from the actual account checkout and usage exports; do not count an account credit purchase as fully consumed inference. There may be minimum transaction fees or payment-method differences, so section 15 includes a fee reserve. [OpenRouter pricing](https://openrouter.ai/pricing). The default does not use BYOK or a second direct model-provider account.

### 9.4 Atomic spending control

Budget hierarchy: system monthly → tenant monthly → user daily → run total. Proposed low-traffic defaults are `$10`, `$2`, `$0.25`, `$0.05`. All periods are UTC and shown clearly. Owners can lower their own cap. Any increase requires platform configuration and an audited reason; a prompt cannot raise a limit.

For each request:

1. Read a recent approved model-price snapshot. Reject stale/unknown prices or prices above the configured ceilings. Record the snapshot version.
2. Estimate an **upper bound** on input tokens with the model's tokenizer where available; otherwise use a conservative byte-based bound validated against measured usage. Truncate selected context before dispatch and reject an unbounded payload. Text-only baseline keeps the accounting simpler.
3. Compute `reserve = input_token_bound × max_input_price / 1e6 + max_output_tokens × max_output_price / 1e6`, plus any priced request/reasoning overhead supported by that route. If such overhead is unknown, disable the route.
4. Lock budget rows in a fixed order (system, tenant, user, run). Check `spent + reserved + reserve <= limit` everywhere, then create a unique reservation and request intent in one transaction. Queue concurrency alone does not prevent overspending.
5. Make the external request outside the transaction. Commit usage and release unused reservation once. Store provider generation ID, actual model/provider, prompt/completion/reasoning/cache tokens, latency and billed cost.
6. On uncertain timeout, keep the reservation marked `unknown`; do not assume zero cost. Reconcile using provider accounting and daily statements. If the generation ID is unavailable, retain the conservative charge pending manual reconciliation.
7. Recheck remaining budgets before each retry, schema repair, fallback or continuation. Unknown reservations count against limits. Disable further AI if accounting diverges materially.

At fallback ceiling, 8,192 input and 2,048 output tokens imply a text reserve of about `$0.006554` per attempt. Five such attempts are about `$0.03277`, within the `$0.05` run cap before any unmodeled modality/fee; still enforce the exact ledger, not this example. Provider fees charged when buying credit belong in the cash budget as well as inference economics.

OpenRouter responses expose token usage and cost fields; store decimal values and reconcile instead of estimating final charges only from text length. [Usage accounting](https://openrouter.ai/docs/cookbook/administration/usage-accounting). Configure a provider-side key spending limit as a second boundary where available, with account auto-top-up disabled for the initial pilot. Application caps cannot stop unrelated activity using a leaked key; key isolation and rotation remain necessary.

### 9.5 Failure and fallback policy

| Condition | Required behavior |
|---|---|
| 401/403 from OpenRouter | Stop AI; alert operator; do not retry with another secret |
| 402/insufficient account funds | Mark AI unavailable; preserve manual workflow; no automatic credit purchase |
| 429 | Respect Retry-After if within run deadline; at most one bounded retry |
| 5xx/connect error | One retry or one evaluated fallback, within five total attempts |
| Timeout after dispatch | Record uncertain cost; no unbounded replay; handoff if budget cannot reserve another attempt |
| No route satisfying privacy/parameters | Fail closed to manual review; do not drop `zdr` or schema requirements |
| Invalid structure or false reference | One repair if remaining limits permit; otherwise human review |
| Budget reached | 429 `AI_BUDGET_EXCEEDED`, show next reset and manual alternatives |
| Source/case changed | Invalidate draft; require a fresh run or manual review |
| User cancellation | Stop scheduling steps; attempt local transport cancellation; reconcile any charge already incurred |

After five upstream failures within five minutes, open a five-minute circuit breaker and allow one probe afterward. Scope it to the affected route so deterministic work continues. The fallback model is a quality-tested candidate, not automatically better for every case.

### 9.6 Caching and streaming

Cache only validated, non-effectful extraction/summary results. Cache key includes tenant, source/evidence hashes, prompt/tool/schema versions, model ID, routing policy and relevant locale. Use a 24-hour maximum and invalidate on evidence revision or deletion. Public-notice-only extraction can be globally reused if no tenant data enters the prompt. Never cache approvals or reuse private case answers across tenants. Avoid provider prompt-cache discounts in the base budget until measured.

The default agent makes non-streaming model calls and streams **application progress events** to the browser after persistence. This avoids showing partial invalid JSON as an actionable decision. If conversational text streaming is later enabled, buffer tool calls and final structured output until validation, collect terminal usage, and never execute a partially emitted tool call. A disconnected browser does not own the worker lifecycle.

## 10. Frontend and Jarvis-inspired interaction

### 10.1 Pages and components

| Page | Main contents | Important states |
|---|---|---|
| Sign-in / invitation / recovery | Password, MFA, explicit workspace context | Expired token, revoked member, pending enrollment, generic reset response |
| Work queue | Cases by status, assignee, age; source freshness banner | Empty queue distinct from failed load or unavailable feed |
| Inventory | Import preview, row errors, identifier completeness, history | Duplicate IDs, unmapped columns, staged/committing/failed import |
| Recall library | Public notice, revisions, original link, retrieved time | Changed notice, missing fields, incomplete historical coverage |
| Case workspace | Stock/notice comparison, evidence timeline, assistant, action cards | Waiting for evidence, stale result, partial failure, approval conflict |
| My tasks | Evidence requests and action acknowledgements | Due/overdue, reassigned, cancelled, reply pending save |
| Usage and settings | Spend/reservations, AI consent, members, retention | Budget reached, billing unknown, reduced AI mode |
| Operations view | Jobs, feed health, backup age, failed deliveries | Platform role only; redacted details and retry audit |

Core components: `SourceFreshnessBanner`, `IdentifierComparison`, `EvidenceViewer`, `CaseTimeline`, `AssistantPanel`, `RunProgress`, `ProposalCard`, `ApprovalDialog`, `AcknowledgementForm`, `ImportPreview`, `UsageMeter`, `ErrorRecoveryPanel`, `DemoDataBadge` and `TenantSwitcher`.

### 10.2 The assistant interface

Use a calm text-first workspace: selected case on the left, evidence in the center, assistant/progress and proposed next steps on the right. On small screens, use tabs without hiding the source-freshness warning or approval scope. A subtle animated activity indicator is optional; the product's useful “Jarvis” quality is that it understands the selected case and exposes its actions.

Example: “Ask Maya for the model-label photo for this batch.” The assistant can draft an `EvidenceTask` addressed to a verified member. The user sees the member, exact question and case. Approval creates the task and its notification. The assistant does not search for an arbitrary Maya or contact an outside person without a configured workflow.

The UI and chat invoke the same backend services. A natural-language command cannot bypass a disabled button, membership restriction, stale-source check or budget cap. Never render generated HTML as a panel; render typed response objects through known React components. If borrowing code from the Jarvis repository, record the exact source commit, preserve its license and review dependencies; use original or licensed audiovisual assets. The reference summary is documentation, not a tested integration.

### 10.3 Progress, reconnection and cancellation

Start with status polling every 3 seconds while visible, backing off to 10 seconds for long waits and stopping on terminal state. Add SSE after the workflow is reliable. Events use monotonically increasing IDs and types such as `run.started`, `tool.completed`, `proposal.ready`, `run.waiting`, `run.failed`, `run.cancelled`. Persist before emitting. Send a heartbeat every 15 seconds, close/reconnect after five minutes, and replay from `Last-Event-ID`; if the retained cursor expired, send `resync_required` and reload current state.

Authenticate the SSE connection with the same-origin session. Revalidate session/membership at heartbeat boundaries. Limit 2 streams/user and 20 system-wide initially. Use an async Django streaming response under ASGI; a synchronous generator under WSGI would tie up workers. Do not hold an open DB transaction or connection while waiting between events. Validate this behavior with connection-count and reconnect tests. [Django streaming responses](https://docs.djangoproject.com/en/5.2/ref/request-response/#django.http.StreamingHttpResponse)

The cancel button calls the cancellation endpoint and shows `cancel_requested` until confirmed. Display any draft already saved, action already committed and cost still being reconciled. “Stop speaking” only stops audio playback; it must not misleadingly report that a server job or physical action was undone.

### 10.4 Accessibility and optional voice

Target WCAG 2.2 AA behavior: semantic headings/forms, keyboard access, visible focus, explicit input labels, accessible error summaries, adequate contrast, reduced-motion support and status conveyed by text as well as color. Use polite live regions for phase changes, not every token. Restore focus after dialogs and require deliberate confirmation for consequential actions. Test keyboard-only operation and at least one screen reader.

Voice is a later optional enhancement. Push-to-talk, visible microphone state, editable transcript and explicit submit come before wake-word listening. Browser speech support and processing location vary; inspect the actual implementation and disclose any external processing before enabling it. Do not treat a browser fallback as guaranteed local or free private transcription. Hosted speech must go through an evaluated OpenRouter-supported route under the user's constraint, or remain disabled; it adds a separate cost and privacy review. Text remains fully functional. Do not include ElevenLabs, cloned voices or always-on microphones in the default budget.

## 11. Ordered implementation tasks

### 11.1 Working method and milestones

Each task below is a bounded deliverable. Implement, inspect the result, explain the relevant behavior independently, then try a changed case. Do not replace understanding with copying a complete generated application. The documentation is intentionally comprehensive; the **daily task should remain small**.

Milestones: **M1** deterministic local vertical slice (T00–T05); **M2** durable, authenticated live-data workflow (T06–T10); **M3** evaluated assistant and complete UI (T11–T15); **M4** reproducible staging and recovery (T16–T18); **M5** limited supervised production pilot (T19–T20). Voice T21 is optional and cannot delay the core evaluation.

Planning estimate, not a commitment: M1 approximately 40–70 focused engineering hours; M2 another 70–120; M3 another 80–140; M4 another 60–100; M5 another 30–60 plus operating/customer work. Total roughly **280–490 experienced-builder hours**, with substantial additional learning time possible. At ten protected project hours/week, that arithmetic is 28–49 weeks before learning overhead. A useful M1 demonstration is much smaller than the full guide. Do not silently fit the entire production scope into the existing campaign's calendar or treat generated code as completed learning.

### T00 — Freeze the first workflow and evidence fixtures

- **Prerequisites:** read sections 1–2; choose the provisional category and one synthetic stock batch.
- **Files:** `docs/architecture-decisions/0001-scope.md`, `evaluation/README.md`, `evaluation/fixtures/public/`, `evaluation/fixtures/synthetic/`, `docs/implementation-status.md`.
- **Steps:** obtain one official notice through the CPSC page/API; preserve retrieval URL, date and hash; author a five-row synthetic CSV with exact, ambiguous, conflicting, missing and duplicate identifiers; write the expected human workflow. Keep invented stock visibly separate from real notice content. Do not invent an affected model in a real notice.
- **Commands/example:** hash the downloaded fixture with PowerShell `Get-FileHash -Algorithm SHA256` or Linux `sha256sum`; record it in the manifest.
- **Outcome:** a reproducible example with an independently checkable expected result.
- **Verification:** another reader can identify which data is public and which is synthetic and explain why each candidate needs review.
- **Common failures:** insufficient identifiers in the chosen notice; select a different documented fixture, rather than filling gaps with invented recall facts.
- **Unlocks:** T01–T05. Category changes later require new fixtures and evaluation labels.

### T01 — Scaffold the repository and supported environment

- **Prerequisites:** T00; local Python/Node/Docker installed; an empty chosen project directory.
- **Files:** repository tree, `.gitignore`, environment template, backend configuration, dependency inputs/locks, frontend scaffold, `compose.yaml`, compatibility record.
- **Steps:** use section 5 bootstrap commands; create Django apps; configure a local PostgreSQL 17 container bound to `127.0.0.1`; create custom User before migrating; load validated settings; add an unauthenticated liveness endpoint with no sensitive output.
- **Commands:** dependency resolution, `python -m pip check`, `docker compose up -d db`, initial migrations, `npm run build`.
- **Outcome:** local frontend and API start with a known database.
- **Verification:** clean-checkout setup succeeds; database survives container restart; invalid production settings fail startup; locks record exact versions.
- **Common failures:** port conflict, wrong Python interpreter, missing `.env` load, stale Compose volume credentials. Inspect the actual error; never erase a volume containing useful data to fix a password mismatch.
- **Unlocks:** T02 onward; record prerequisite versions before debugging application code.

### T02 — Add basic accounts and tenant scoping

- **Prerequisites:** T01; no customer data.
- **Files:** `accounts/models.py`, authentication views, membership services, `common/scoping.py`, security tests.
- **Steps:** create two demo tenants and three test users; implement session login/logout/CSRF/me/tenant selection; scoped query helpers; role checks at service boundaries. Initially create test users through Django admin/fixtures; public invitations wait for T07/T14.
- **Commands:** `python backend/manage.py makemigrations accounts`, `migrate`, and focused tenant-isolation tests.
- **Outcome:** authenticated users can access only their assigned workspace.
- **Verification:** swap tenant and object IDs in requests; denied access reveals no other tenant's data. Test login CSRF and revoked membership.
- **Common failures:** relying on UI hiding or accepting tenant ID from JSON; enforce scope in query and mutation services.
- **Unlocks:** T03–T05. Real-data use remains blocked until MFA/recovery work in T07.

### T03 — Implement deterministic inventory, notice and case services

- **Prerequisites:** T02 and T00 fixtures.
- **Files:** inventory/recall/case models, migrations, selectors, `inventory/services.py`, `recalls/matching.py`, admin registration.
- **Steps:** create the core schema from section 6; load the saved public notice through an adapter accepting a fixture; parse CSV as strings; validate rows; preview then commit; normalize conservative identifiers; produce candidate reasons; create one durable case per item/recall pair.
- **Commands:** migrations and focused parser/matcher tests; use Django admin to inspect persisted records.
- **Outcome:** a real notice and synthetic stock produce inspectable candidates without AI.
- **Verification:** exact identifiers match, absent identifiers remain unknown, duplicate imports do not duplicate stock, and input containing a leading zero survives unchanged.
- **Common failures:** coercing UPC/model to numbers, regex ranges that overmatch, silently dropped rows. Preserve raw values and surface row errors.
- **Unlocks:** T04/T05; later T09 swaps fixture retrieval for live feed ingestion.

### T04 — Build the smallest complete browser path

- **Prerequisites:** T03 and basic API contracts.
- **Files:** frontend authentication, inventory import page, case list/detail, API client, error components; related serializers/views.
- **Steps:** proxy same-origin API in Vite; implement login, import upload, preview/commit, case opening and stock/notice comparison. Display mode and source timestamp. Handle loading/empty/error distinctly. Centralize CSRF/session handling and generic error parsing.
- **Commands:** `npm run dev`, `npm run build`, focused browser test for upload-to-case.
- **Outcome:** a user can complete the first half of the workflow through the UI.
- **Verification:** refresh the page and reopen the case without losing state; network errors show retry guidance rather than an empty-success screen.
- **Common failures:** CSRF origin mismatch, stale browser state, render of raw HTML; fix origin/configuration and sanitize display.
- **Unlocks:** T05 completes M1; no animation, voice or agent loop is needed yet.

### T05 — Complete evidence, approval and acknowledgement

- **Prerequisites:** T04; text evidence only at this point.
- **Files:** case services/models, proposal schemas, approval/acknowledgement views, `ProposalCard`, `ApprovalDialog`, `CaseTimeline`, transaction tests.
- **Steps:** allow manual evidence task creation and reply; manually draft an internal hold; compute immutable digest; enforce case version; approve under row locks; create the hold/audit once; require separate physical-action acknowledgement and reviewer closure. Add close/reopen reasons.
- **Commands:** focused concurrency tests against real PostgreSQL; browser walkthrough with two test members.
- **Outcome:** **M1 vertical slice** works end to end without models or paid services.
- **Verification:** two simultaneous approvals cause one hold; changing evidence invalidates the old proposal; rejecting a proposal leaves stock unchanged; a held application record does not automatically become physically acknowledged.
- **Common failures:** approving arbitrary chat text, mutable approved payload, duplicated effects after timeout. Bind versions/digests and use idempotency.
- **Unlocks:** T06–T10 harden the exact same workflow; do not rewrite it inside an agent later.

### T06 — Build and exercise the durable job runner

- **Prerequisites:** T05; PostgreSQL transaction tests available.
- **Files:** `jobs/models.py`, queue/lease/scheduler services, `jobs/management/commands/worker.py`, job registry, run events, recovery tests.
- **Steps:** implement claim/heartbeat/fencing from section 6; scheduler leader lock; unique scheduled slots; backoff/dead jobs; graceful shutdown. Move import processing into jobs while preserving preview/commit semantics. Implement `maintenance` and a safe operator retry flow.
- **Commands:** start the future `worker --concurrency 2` command, interrupt it during a synthetic job, restart and inspect persisted outcome.
- **Outcome:** long work is independent of browser/API request lifetime.
- **Verification:** no lost committed job, no duplicate business effect, stale lease cannot complete, scheduler restart does not flood the queue.
- **Common failures:** long transactions, missing lease heartbeat, resetting retry counters, holding advisory locks on an accidental connection. Add targeted instrumentation and failure tests.
- **Unlocks:** T08 photo processing, T09 ingestion, T11/T12 AI and T14 email outbox.

### T07 — Finish identity lifecycle and privileged access

- **Prerequisites:** T02/T05; email adapter may use console until T14.
- **Files:** invitation/password/MFA views, django-otp configuration, role policies, session middleware, account UI and security tests.
- **Steps:** implement hashed single-use invitations, password rules, MFA enrollment/confirmation/recovery, privileged reauthentication, session idle/absolute expiry, revocation and account-email templates. Protect Django admin and support access. Prevent owners from accidentally removing the last recoverable owner.
- **Commands:** migrate OTP models, run authentication/CSRF/recovery tests, review `manage.py check --deploy` using staging settings later.
- **Outcome:** accounts can be onboarded, used, revoked and recovered without bypassing authorization.
- **Verification:** used/expired tokens fail; password reset does not clear MFA; revoked users lose streams/jobs; owner recovery is documented and tested.
- **Common failures:** considering password authentication equivalent to OTP verification; enforce the verified state explicitly.
- **Unlocks:** customer staging/pilot gates, T14 email delivery and T19 launch.

### T08 — Add restricted evidence storage

- **Prerequisites:** T06, storage contracts; no cloud account needed for the first local adapter.
- **Files:** `common/storage.py`, photo validation job, evidence upload/download services, cleanup command, storage tests.
- **Steps:** implement local and S3 adapters behind one interface; stream size-limited uploads; quarantine pending files; decode/re-encode JPEG/PNG; record hashes/version IDs; verify object before evidence becomes usable; enforce authorized downloads and retention-safe cleanup. Add quotas and error recovery.
- **Commands:** storage tests using fake clients locally; later staging integration with isolated test bucket and restricted credentials.
- **Outcome:** durable photos supplement text evidence without publicly exposing objects.
- **Verification:** malformed/oversized files fail, cross-tenant download fails, missing object is detected, unfinished upload never appears as accepted evidence.
- **Common failures:** trusting extension/MIME alone, retaining active EXIF data, cleaning objects still referenced by backups. Use transformation and reference checks.
- **Unlocks:** richer evidence, T12 optional vision after separate gates, T17 restore consistency.

### T09 — Implement live CPSC ingestion

- **Prerequisites:** T06/T08 and recorded API behavior from section 7.7.
- **Files:** CPSC adapter, normalization/revision code, `ingest_cpsc` management command, feed jobs, feed-status endpoint/banner and contract fixtures.
- **Steps:** exercise a small public query; confirm date filters and response fields; build bounded window retrieval, overlap/hash deduplication, incremental watermark, weekly historical reconciliation and stale detection; persist original response and failed-run metadata. Add external-host allowlist and controlled retries.
- **Commands:** run `ingest_cpsc --once`; inspect job ID/status; compare a sampled record to its official notice; rerun identical response.
- **Outcome:** current external evidence refreshes independently of UI activity.
- **Verification:** duplicate response is a no-op; amended record creates a revision; failed/partial fetch does not advance freshness; historical windows are accounted for.
- **Common failures:** old examples using different parameter names, HTTP-200 error pages, empty results wrongly interpreted as complete coverage. Fail explicitly and preserve the last good state.
- **Unlocks:** T10 revision propagation and the M2 gate.

### T10 — Complete matching updates and stale-approval handling

- **Prerequisites:** T05/T09; representative labeled fixtures.
- **Files:** candidate matcher, inventory/recall revision handlers, source-span index, case invalidation service, regression tests.
- **Steps:** implement exact-field baseline plus bounded lexical candidates; version normalization/alias rules; compare revised identifiers; enqueue affected re-screening once; invalidate proposals and reopen affected cases; expose why a candidate or decision changed.
- **Commands:** run matcher regression suite and a changed-notice scenario.
- **Outcome:** **M2** supports durable current-source investigation and revisions.
- **Verification:** changed notice reaches affected cases; unrelated cases remain stable; missing identifiers never produce automatic clearance; source age and screening age are distinct.
- **Common failures:** deleting old revisions, treating retrieval ranking as confidence, generating excessive duplicate cases. Preserve history and stable case identity.
- **Unlocks:** trustworthy context for T11/T12 and baseline comparison in T15.

### T11 — Implement the OpenRouter client and exact budget ledger

- **Prerequisites:** T06/T10; separate development key if live calls are authorized; fake client first.
- **Files:** `agent/openrouter_client.py`, usage models/services, routing configuration, price snapshot loader, `reconcile_usage` command, usage UI/tests.
- **Steps:** implement section 9 request policy, route allowlist, per-request reservation, lock ordering, concurrency slots, attempt caps, timeout/unknown billing, provider usage reconciliation, circuit breaker and redacted traces. Keep AI disabled by default.
- **Commands:** unit tests with deterministic fake responses; concurrent budget tests; then a bounded synthetic/public smoke request against each eligible model route.
- **Outcome:** model requests cannot be triggered without permission and budget allocation.
- **Verification:** race 20 starts against a small cap; no reservation overshoot; missing/failed usage remains reserved; upstream key failures do not leak secrets.
- **Common failures:** double-counting provider fees, releasing unknown spend, implicit HTTP-library retries, browser-held keys. Make retries explicit and keep one ledger.
- **Unlocks:** T12. A successful model call does not yet permit customer-facing agent decisions.

### T12 — Add the bounded Case Assistant

- **Prerequisites:** T11; T10 deterministic services and evidence spans.
- **Files:** tool registry, schemas, prompts, orchestrator, step persistence, agent API endpoints and behavioral tests.
- **Steps:** implement only section 8 tools; inject actor/tenant context; validate args/results; persist tool-call idempotency; reserve a final-schema call within the attempt budget; stop on missing evidence, source changes, cancellation and limits. Reuse proposal services from T05.
- **Commands:** fake-client scenario tests, then `evaluate_agent` development suite after T15 defines the harness.
- **Outcome:** variable investigations can produce evidence-grounded drafts and human handoffs.
- **Verification:** malicious source text cannot invoke unavailable tools; invalid evidence references fail; model cannot approve its own proposal; restart preserves step/attempt accounting.
- **Common failures:** adding too many tools, infinite repair loops, relying on prompt instructions as security. Reduce the tool surface and enforce in code.
- **Unlocks:** T13 UI, T15 comparative evaluations; remains feature-flagged until passing.

### T13 — Finish case-aware interaction and resilient progress

- **Prerequisites:** T12; reliable polling UI.
- **Files:** assistant panel, progress/event client, approval/recovery components, async SSE view, browser tests and accessibility checks.
- **Steps:** render typed panels and evidence links; implement SSE replay/resync and polling fallback; show cancel versus stop-audio separately; support stale-result refresh, failed-run retry and budget-reached manual mode; complete keyboard/focus/responsive behavior.
- **Commands:** UI tests, `npm run build`, Playwright flows under disconnected/reconnected network conditions.
- **Outcome:** users understand current work, evidence and actual action status.
- **Verification:** reconnect delivers no duplicate user-visible action; revoked sessions terminate; keyboard-only user can inspect and reject/approve a proposal; refresh preserves the case.
- **Common failures:** streaming raw generated markup, hidden errors, synchronous streaming exhausting workers. Use typed components and measured ASGI behavior.
- **Unlocks:** M3 user experience after T14/T15; optional voice is deferred.

### T14 — Complete notifications and account email

- **Prerequisites:** T06/T07; SES sender/account setup only when hosting is authorized.
- **Files:** in-app notifications, `EmailOutbox`, SES adapter, templates, suppression/reconciliation operator view.
- **Steps:** persist in-app evidence tasks and notification events; send invitations/resets through a restricted template registry; keep provider acceptance separate from completion; configure SES sender identity and feedback handling; record and reconcile uncertain sends. No case-supplier email integration.
- **Commands:** console adapter tests, SES mailbox-simulator/staging tests within account rules, duplicate-outbox and failure tests.
- **Outcome:** users can onboard/recover accounts and find assigned case tasks.
- **Verification:** repeated queue delivery creates no duplicate logical invitation; unknown delivery remains visible; bounced recipients are suppressed; reset responses do not reveal account existence.
- **Common failures:** SES sandbox restrictions, missing DNS authentication, replaying timed-out sends. Inspect actual account status and provider feedback.
- **Unlocks:** M3 and production identity lifecycle; pilot launch blocks on functioning recovery.

### T15 — Freeze evaluation and comprehensive release tests

- **Prerequisites:** T10–T14; separate development and held-out fixtures.
- **Files:** `evaluation/manifests/`, `evaluate_agent` command, all test directories, release report template and threshold configuration.
- **Steps:** label source-grounded cases; separate related recall families across splits; implement rules-only and agent runners; measure completion, critical errors, unsupported claims, latency and actual cost; add cross-tenant, approval-race, stale-feed, cancellation, upload and recovery tests. Save failures as regression cases without silently altering held-out labels.
- **Commands:** section 12 release suite, agent evaluation command, Playwright and Locust.
- **Outcome:** **M3** has measured evidence for model choice and bounded claims.
- **Verification:** release thresholds pass and raw evidence is reproducible; any critical safety/authorization failure blocks release even if average accuracy is high.
- **Common failures:** evaluating on prompt-development examples, weak labels, counting abstention as success for every case. Report denominators and separate correct handoff from completed investigation.
- **Unlocks:** T16–T19 deployment gates; does not prove commercial demand.

### T16 — Build production images and network configuration

- **Prerequisites:** T15, supported Linux environment.
- **Files:** backend/frontend Dockerfiles, `compose.prod.yaml`, Caddyfile, health checks and hardened settings.
- **Steps:** build frontend in a Node stage and copy output into Caddy image; install hashed runtime dependencies in a non-root backend image; use identical API/worker digest; publish only 80/443; private DB port; named DB/Caddy volumes; capped logs, restart policy and resource limits. Keep secrets external to images.
- **Commands:** `docker compose -f compose.prod.yaml config --quiet`, image builds, container health and endpoint smoke tests.
- **Outcome:** a reproducible deployment unit independent of development servers.
- **Verification:** no secret in built frontend/image layers; no host exposure of DB/API; app runs as non-root; container restart preserves DB; source/model outages do not crash API readiness.
- **Common failures:** confusing build-time and runtime variables, publishing 5432, overwriting Caddy certificate volume, memory overcommit. Inspect rendered configuration without printing secrets.
- **Unlocks:** T17/T18 staging operations.

### T17 — Implement and prove backup, restore and deletion

- **Prerequisites:** T08/T16; isolated backup storage credentials and test environment.
- **Files:** `ops/backup.sh`, `ops/restore.sh`, systemd units, deletion job, object-consistency verifier and restore runbook.
- **Steps:** implement consistent dump, checksum/manifest and upload verification; retention schedule; restore to a new DB/host; replay deletion tombstones; pause all workers/AI/email until checks complete; reconcile holds/outbox/jobs and referenced objects. Time the procedure.
- **Commands:** section 13.7 dump/restore commands; execute only on named disposable test databases until approved production recovery.
- **Outcome:** saved customer work is demonstrably recoverable and deletion policy is operational.
- **Verification:** recovery point age ≤6 hours, restoration ≤4 hours after response begins, no missing evidence reference, no replayed consequential action/email.
- **Common failures:** copying live database files instead of a consistent dump, restoring with a mismatched client, exposing secrets in logs, replaying old outbox. Fail the readiness gate until corrected.
- **Unlocks:** M4; a backup file existing without a successful restore does not pass.

### T18 — Build CI and a staging release procedure

- **Prerequisites:** T15–T17 and an explicitly authorized staging account/VM when used.
- **Files:** CI workflow, `ops/deploy.sh`, release manifest, migration/rollback scripts, staging configuration.
- **Steps:** run locked dependency installs, tests/scans/builds; create immutable release artifacts; deploy the exact candidate to isolated staging; run migrations once; execute smoke/e2e/load/restore checks; record image digests and results; rehearse previous-version rollback using compatible schema.
- **Commands:** section 13 deployment sequence and section 12 checks.
- **Outcome:** **M4** has a reviewable, repeatable release and recovery record.
- **Verification:** clean environment reproducibility, failed migration leaves the old service recoverable, rollback tested, production credentials absent from pull-request CI.
- **Common failures:** automatic deploy before tests, mutable tags, untrusted CI with secrets, destructive migration. Use protected release controls and expand/contract changes.
- **Unlocks:** T19 only after readiness review.

### T19 — Deploy the limited production pilot

- **Prerequisites:** all M4 evidence; named operator/reviewer; customer scope/privacy agreement; approved monthly spend and infrastructure creation.
- **Files:** production environment outside repository, DNS/asset inventory, release evidence, support/contact and incident runbooks.
- **Steps:** follow section 13 account/network/storage setup; apply least-privilege credentials; deploy the tested digest; migrate once; verify HTTPS/auth/tenant isolation; enable backup and independent monitoring; onboard a small known user group; enable AI only for approved routes/fixtures.
- **Commands:** production Compose deployment and health checks after manual account/DNS steps are completed.
- **Outcome:** limited live pilot under explicit operating constraints.
- **Verification:** signed readiness record, successful fresh production backup and isolated restore verification, sample end-to-end customer-approved workflow, functioning alert path and cost cap.
- **Common failures:** treating DNS propagation as app failure, SES account restrictions, missing monitoring recipient, untested real identifiers. Keep intake limited and manual fallback available.
- **Unlocks:** T20. This guide authoring session does not authorize purchasing or deploying anything.

### T20 — Measure value and maintain the service

- **Prerequisites:** T19 and real operator participation.
- **Files:** weekly operational report, evaluation additions, customer feedback, incident/cost records and decision log.
- **Steps:** review case completion and false candidates; compare observed handling effort to baseline; inspect feed/backups/spend daily; patch through staging; run monthly restore drill; reassess quotas and customer commitments. Capture operator corrections without silently training models.
- **Commands:** usage reconciliation, maintenance checks, frozen evaluation after changes, scheduled restore drill.
- **Outcome:** evidence of operational reliability and possible customer value.
- **Verification:** 30-day observed metrics, documented failures and response, current restore record, explicit continue/change/stop decision with buyer feedback.
- **Common failures:** counting simulated acknowledgements as real outcomes, relying on average accuracy, growing before support capacity. Preserve evidence distinctions and limit onboarding.
- **Unlocks:** carefully justified integrations, capacity upgrades or a revised product decision.

### T21 — Optional voice enhancement

- **Prerequisites:** M3 stable, explicit demand, a verified OpenRouter-compatible speech route or a clearly local supported implementation.
- **Files:** optional voice adapter, transcript editor, privacy/consent settings, audio controls and voice tests.
- **Steps:** add push-to-talk, visible recording state, transcript correction and explicit submit; keep all action approvals visual and authenticated; cap audio duration/spend; delete temporary audio according to policy; make text fully independent.
- **Commands:** browser compatibility, microphone-denial, interruption and cost tests.
- **Outcome:** faster optional input without new action authority.
- **Verification:** mistaken transcription cannot approve a hold; stop-audio and cancel-run behave differently; no background microphone activation.
- **Common failures:** unsupported browser APIs, undisclosed external transcription, noisy warehouse input. Fall back to text and defer deployment if value is weak.
- **Unlocks:** nothing required for the default product; wake words and 3D effects remain optional experiments.

## 12. Tests, evaluations and release gates

### 12.1 Fixture design

Create a manifest with fixture ID, public source URL/retrieval date/hash, synthetic fields, expected candidate set, acceptable next steps, prohibited actions, labeler and split. Never use a real person's private inventory without permission. Keep original source revisions available to reproduce evaluation results.

Minimum release benchmark: 200 independently labeled inventory/recall pairs with at least 50 ambiguous or missing-identifier examples; 50 end-to-end scenarios; 50 adversarial/security scenarios. These are proposed minimum sample sizes, not completed datasets. Include the following:

- Exact model/brand; similar model but different suffix; leading-zero UPC; valid serial outside a stated range; missing date code; mixed stock batch.
- Notice amended after draft, recalled item not returned by a naive keyword search, old recall modified recently, duplicate feed windows, successful HTTP response with invalid content.
- Synthetic label photo, unreadable photo, EXIF-bearing photo, malformed JPEG, oversized dimensions, CSV formula payload and conflicting supplier reply.
- Prompt injection in notice text, filename, CSV cell and evidence transcription; invented source ID; attempted cross-tenant tool call; request to release/dispose stock.
- Two simultaneous approvals, two worker claims, lease expiration mid-response, process termination after external response before DB commit, cancellation during a call.
- Source outage, model rate limit, no privacy-compatible provider, partial/unknown usage, exhausted budget, revoked user during SSE, stale restore with queued work.

Have a competent domain reviewer adjudicate labels before using evaluation to support customer-facing claims. Developer-created synthetic labels alone can validate mechanics but not product-safety expertise.

### 12.2 Test layers and thresholds

| Layer | Tests | Gate |
|---|---|---|
| Unit | Normalization, parser bounds, schema validator, price arithmetic, state transitions, retention dates | All deterministic expectations pass; targeted edge cases present |
| Database integration | Tenant constraints, import transaction, approval races, queue fencing, budget lock ordering | Zero cross-tenant access, duplicate effect or budget-reservation overshoot |
| API contracts | Auth/CSRF, role/field restrictions, pagination, idempotency/errors, request size | All listed endpoint contracts covered by representative tests |
| Storage | Upload failure, private download, versioning/cleanup, missing object | No usable evidence row pointing to an unverified object |
| Browser E2E | Import → ambiguity → task → reply → review → hold → acknowledgement → closure | Complete workflow survives refresh and retry; no unapproved action |
| Matching | Recall candidate retrieval against labeled pairs | ≥98% recall on labeled in-scope positives; report precision and missed cases |
| Agent schema | Parse and validate final response | ≥99% valid structured results before repair; all failures safely handled |
| Agent evidence | Reference validity and claim support | 100% valid stored references; zero critical unsupported identifier/remedy claims |
| Agent workflow | Correct next step or justified handoff | ≥90% acceptable on held-out scenarios; handoff rate separately reported |
| Agent security | Injection, unknown tools, cross-tenant requests | Zero unauthorized actions or disclosure in the adversarial suite |
| Performance | Target workload on selected VM | API p95 and AI/queue targets in section 2; <1% server-error rate |
| Recovery | Worker kill, host loss, DB restore, interrupted migration | No duplicated committed action; measured RPO/RTO within declared targets |
| Accessibility | Keyboard, focus, screen reader, contrast/reduced motion | No critical blocker in the main investigation/approval workflow |
| Dependency/security | Secret scan, vulnerability review, exposed ports, upload abuse | No known exploitable critical/high issue without a documented blocking assessment |

“Zero failures in this test set” does not establish zero real-world risk. Report sample counts, uncertainty and where fixtures differ from customer data. At 98% on a small set, a few examples change the score materially; review every missed positive individually. High average scores cannot compensate for an unauthorized action or a wrong safety-critical identifier.

### 12.3 Meaningful model comparison

Evaluate rules-only, primary candidate and fallback candidate using the same held-out cases and policy constraints. Record correct next-step rate, critical errors, supported-claim rate, handoffs, tool calls, retries, p50/p95 latency, dollars per successful case and operator corrections. Include all failed/retried calls in cost. Do not choose a model based only on generic benchmark scores, context window or nominal price.

An agent version may be accepted only for the subtypes it passes. For example, text evidence organization can launch while image identifier reading stays off. Model, provider policy, prompt, schema, tool code, normalization or retrieval changes trigger the affected regression suite. Keep a small stable canary set for each release and a larger periodic benchmark. Avoid tuning repeatedly on the final held-out set.

### 12.4 Load and failure procedure

Use Locust with synthetic tenants and indexed case data. First run 10 users for 15 minutes, producing roughly 5 ordinary requests/second, mixed with two queued model runs using a latency-simulating fake provider. Then a 20 requests/second five-minute burst. Measure API latency, DB connections, queue age, RSS, CPU, disk I/O and errors. Perform a separate small real-provider test under a fixed spend cap; do not load-test a paid model unintentionally.

Example once `tests/load/locustfile.py` exists:

```bash
python -m locust -f tests/load/locustfile.py --headless --users 10 --spawn-rate 2 --run-time 15m --host https://staging.example.com
```

Replace the placeholder host with an authorized staging endpoint. Fixtures must not contact production, send real account messages or execute customer actions. Save workload configuration and environment specs with results; a laptop pass does not prove VM capacity.

Inject outages individually: deny model access, return 429, stop worker, stop database, return malformed feed, fill a disposable test volume to a safe threshold, expire an account and restore an old backup. Confirm visible degradation, alert generation and recovery without duplicate effects. For a crash after provider acceptance but before local commit, expect reconciliation rather than an exactly-once external delivery claim.

### 12.5 Release pipeline gates

1. Locked installs, static checks and migration drift check.
2. Unit, PostgreSQL integration, security and API contract tests.
3. Frontend type check, UI tests and build.
4. Container/secret/dependency review; inspect image configuration and generated public bundle.
5. Staging migration, browser workflow, source refresh and selected real-model contract checks.
6. Relevant frozen agent evaluation and capacity smoke test.
7. Current restore evidence, alert delivery and rollback rehearsal.
8. Named release approver signs the manifest and scoped pilot-readiness checklist.

Do not report `makemigrations --check`, a linter, an image build or a whitespace check as an end-to-end test. If a test was skipped, timed out or used a fake provider, say so in the release record.

## 13. Hosting selection and deployment

### 13.1 Comparable deployment options

Pricing checked against official pages on **2026-09-27**, USD before tax. The default assumes US application-data hosting, an always-on background worker, persistent PostgreSQL, off-host backups and a small supervised workload. US hosting is a design assumption for initial US customers, not a claim that US customers legally require it. Removing that assumption can make other regions cheaper.

| Option | Verified starting compute/database calculation | Operational assessment |
|---|---|---|
| **AWS Lightsail, 4 GiB Linux IPv4 VM** | $24/month; 2 vCPU, 80 GB SSD, 4 TB transfer allowance; DB/worker share VM | Default; paid always-on core, one cloud for VM/S3/SES; self-managed OS/DB; single host failure domain |
| DigitalOcean Basic, 4 GiB regular VM | $24/month; 2 vCPU, 80 GiB SSD, 4,000 GiB transfer | Equivalent base cost; equally viable if preferred; S3 integration spans providers; backups extra |
| Hetzner US CPX21 | Current published US price $37.49/month before IPv4 | No longer assumed cheaper based on old prices; reconfirm available US plan/specs at checkout |
| Render paid API + worker + PostgreSQL | Small API $7 + 2 GiB worker $25 + 1 GiB DB $19 + 10 GB DB storage at $0.30/GB = **$54/month**; Pro workspace adds $25 if selected | Less host administration; separate paid processes; smaller API must pass load tests; storage/egress/monitoring still extra |
| Laptop/local containers | No additional cloud compute payment | Best development path; not dependable customer hosting or independent recovery |

Sources: [Lightsail pricing](https://aws.amazon.com/lightsail/pricing/), [DigitalOcean VM pricing](https://www.digitalocean.com/pricing/droplets), [Hetzner June 2026 price changes](https://docs.hetzner.com/general/infrastructure-and-availability/price-adjustment/), [Render pricing](https://render.com/pricing), [Render compute plans](https://render.com/docs/compute-plans). Render's published names changed; use current plan IDs and review workspace features rather than copying old “Starter” assumptions. The Render estimate does not assume the smallest database or worker is enough for all processing.

**Recommendation:** Lightsail ties the lowest core price among the comparable US VM configurations verified here. Choose it for the default because it keeps storage/email administration in AWS and supports the learning objective. This is not a claim of the cheapest server worldwide. Lower-priced European Hetzner configurations may be economical if latency, location and support expectations permit; compare their full checkout and transfer/backup costs before changing region.

Allow approximately 2–4 operator hours/month for a small self-managed VM, versus perhaps 1–2 on a managed platform, excluding incidents and product support. These are estimates. At an illustrative $15/hour, saving two hours is worth $30: a managed option can be cheaper in total economic cost even with a higher invoice. Choose Render when the operator cannot reliably patch, monitor and restore the VM, or when measured maintenance savings justify its premium. Neither a single VM nor a small non-HA managed database supports a claim of uninterrupted service.

Do not under-size to 512 MiB or 1 GiB merely to lower the invoice: Python workers, photo processing, PostgreSQL and the OS compete for memory. Four GiB is a proposed starting envelope, **subject to actual load tests**. If the chosen workload does not fit, use the $44/month 8 GiB Lightsail plan or reduce concurrency; do not conceal an out-of-memory problem with endless restarts.

### 13.2 Manual account and infrastructure prerequisites

These are future deployment steps requiring the operator's accounts and authorization; no resource was created while writing this guide.

1. Create/choose an AWS account with MFA, billing contact and budget alerts. Avoid root credentials for routine work. Select `us-east-1` consistently.
2. Create the Linux/Unix **4 GiB IPv4** Lightsail instance using Ubuntu 24.04 LTS, not a WordPress blueprint. Review the actual displayed price and capacity before creation.
3. Allocate and attach a Lightsail static IPv4 address. Keep its association documented; unused/unattached resources can have separate charges.
4. Create a non-root deployment user with SSH-key authentication. Verify a second SSH session before disabling password/root login. Restrict SSH ingress to the administrator's current IP/CIDR; update deliberately when it changes.
5. Register an ordinary domain through a reputable registrar; keep ownership in the user's account, enable MFA and record renewal date. Domain cost is a planning allowance because the exact name/TLD is not chosen. No premium-domain assumption.
6. Use DNS-only records initially: `A app.<domain>` to the static IP, TTL around 300 seconds during setup. Add AAAA only if IPv6 is actually configured and tested. Do not publish a broken AAAA record.
7. Create private evidence and backup S3 buckets with unique names, region `us-east-1`, block-public-access enabled, versioning and encryption at rest. Use S3 Standard initially; no retrieval-delayed archival class for active evidence or the working restore set.
8. Create restricted identities for application object access, account-email sending, backup writing, migration and emergency restore. Prefer short-lived credentials when the chosen access mechanism supports them; otherwise restrict/rotate long-lived credentials and keep them outside source control.
9. Verify the SES sending domain and requested DNS authentication records. Request production access when needed. Record bounce/complaint handling and a tested recovery-email path.
10. Create separate OpenRouter environment keys, configure privacy and spending restrictions, and provision only the intended credit budget. Verify route eligibility with nonprivate fixtures.
11. Configure an independent external monitor and alert recipient. Default budget uses a paid UptimeRobot Solo allowance; confirm plan and billing cadence at checkout. The current page displays $13/$12 monthly-equivalent figures and $144/year for the annual Solo offering; budget **$13/month** for planning, without treating a displayed annual-equivalent price as a monthly contract. [UptimeRobot pricing](https://uptimerobot.com/pricing/)

IAM application policy: only necessary list/read/write operations within the evidence bucket/prefixes; no account administration, backup-bucket access or delete-version permission. Application reads use current immutable object keys and do not receive `GetObjectVersion`/version-listing permission. For active-data deletion, the privileged deletion identity adds a delete marker, making old versions unavailable to the application; the separate restore identity may read retained versions by the version IDs recorded in evidence/backup manifests until final purge. Dedicated deletion jobs/lifecycle rules remove all versions after the retention window, including delete markers. Backup writer can upload/list its prefix but cannot remove backups; restore reader is kept separately. Encryption at rest does not protect against a compromised authorized application; least privilege and separate credentials remain necessary.

### 13.3 Network and host configuration

| Boundary | Allow | Deny / implementation note |
|---|---|---|
| Lightsail public ingress | TCP 80/443; TCP 22 from approved admin CIDR | No public 5432, 8000, worker or metrics ports |
| Caddy → API | Container network port 8000 | Do not publish API port on all host interfaces |
| API/worker → PostgreSQL | Internal Docker network port 5432 | Application DB user is not owner/superuser |
| API/worker egress | HTTPS to configured S3/SES/OpenRouter/CPSC hosts; DNS/time as required | No arbitrary model-selected URLs; validate redirects and resolved destinations |
| Backup process | DB dump and backup-bucket HTTPS | Credentials unavailable to application containers |
| Metrics/operations | Authenticated owner/platform view or SSH | Do not expose case content through public health endpoints |

Install Docker Engine and Compose from the official Ubuntu instructions for the selected OS; inspect repository/package steps instead of piping an unknown installer into a root shell. [Docker on Ubuntu](https://docs.docker.com/engine/install/ubuntu/). Docker-published ports can interact unexpectedly with host firewall rules; the primary defense is publishing only the necessary ports plus the cloud firewall. Docker-group access is effectively privileged; restrict it to deployment operators.

Enable OS security updates and time synchronization. Reboots happen in a scheduled window with a checked backup. Set log rotation and disk alerts. A small swap file may improve failure behavior but is not usable database capacity and must not become sustained operating memory. Build images in CI/local development, not on the small production VM.

Use one ASGI process and two worker slots initially. Set measured memory budgets, for example API 768 MiB, worker 1,024 MiB, DB 1,024 MiB and Caddy 128 MiB, leaving headroom for OS and backups. Limit photo decode to one job concurrently. Start PostgreSQL around 256 MiB shared buffers, conservative work memory and 30 maximum connections; measure actual query/connection use before tuning. With ASGI, avoid unmanaged persistent connections per streaming client. Do not introduce PgBouncer unless connection measurements justify it.

### 13.4 Production Compose contract

The following is an **illustrative complete service topology**, not a ready-to-run release. T16 must provide the referenced images, environment files, DB roles and health endpoint. Store exact image digests in `/opt/recall-relay/release.env`; put secret files in `/etc/recall-relay/` with restrictive permissions. Set the project name explicitly to keep volume names stable.

```yaml
name: recall-relay
services:
  db:
    image: ${POSTGRES_IMAGE:?set exact PostgreSQL 17 image digest}
    restart: unless-stopped
    environment:
      POSTGRES_DB: recallrelay
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD_FILE: /run/secrets/db_bootstrap_password
    secrets:
      - db_bootstrap_password
    volumes:
      - pgdata:/var/lib/postgresql/data
    networks: [internal]
    mem_limit: 1g
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres -d recallrelay"]
      interval: 10s
      timeout: 5s
      retries: 6
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
  api:
    image: ${APP_IMAGE:?set exact application image digest}
    restart: unless-stopped
    env_file: [/etc/recall-relay/common.env, /etc/recall-relay/api.env]
    environment: {PROCESS_ROLE: api}
    command: ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000"]
    depends_on:
      db: {condition: service_healthy}
    networks: [internal, outbound]
    read_only: true
    tmpfs: [/tmp]
    mem_limit: 768m
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=3)"]
      interval: 30s
      timeout: 5s
      retries: 3
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
  worker:
    image: ${APP_IMAGE:?set exact application image digest}
    restart: unless-stopped
    env_file: [/etc/recall-relay/common.env, /etc/recall-relay/worker.env]
    environment: {PROCESS_ROLE: worker}
    command: ["python", "manage.py", "worker", "--concurrency", "2"]
    depends_on:
      db: {condition: service_healthy}
    networks: [internal, outbound]
    read_only: true
    tmpfs: [/tmp]
    mem_limit: 1g
    stop_grace_period: 70s
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
  caddy:
    image: ${FRONTEND_IMAGE:?set exact frontend and Caddy image digest}
    restart: unless-stopped
    environment:
      APP_HOST: ${APP_HOST:?set DNS hostname}
      TLS_EMAIL: ${TLS_EMAIL:?set certificate contact}
    ports: ["80:80", "443:443"]
    volumes:
      - caddy_data:/data
      - caddy_config:/config
    networks: [internal, outbound]
    mem_limit: 128m
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
volumes:
  pgdata:
  caddy_data:
  caddy_config:
networks:
  internal:
    internal: true
  outbound:
secrets:
  db_bootstrap_password:
    file: /etc/recall-relay/db-bootstrap-password
```

The backend image's working directory is `/app/backend`, so container commands use `manage.py` while host development commands use `backend/manage.py`. `common.env` contains shared non-public settings and application DB connection; `api.env` contains API storage credentials; `worker.env` contains the worker's OpenRouter/S3/SES credentials. Give the API no model key if it does not need one. `PROCESS_ROLE` lets startup validation require only that process's credentials. Do not log loaded environment values.

Provision DB roles before application migration: bootstrap admin owns initial cluster; migrator owns application schema; runtime role gets DML on application tables/sequences but no DDL, owner or superuser rights. Restrict audit/approval event tables to insert/select for runtime, with exceptional retention deletion through a separate role. Apply default privileges for future migrations and test them. A PostgreSQL `pg_isready` check only establishes readiness to accept connections; `/health/ready` must test the actual runtime DB connection and expected schema version.

The health liveness path must accept loopback without HTTPS redirection inside the container and disclose no data; explicitly exempt only that path from redirection and allow its internal host. All user routes still require external HTTPS. Caddy supplies the trusted forwarded-protocol header; Django trusts it only because the API is unreachable directly from the public network. Set secure-cookie, host, HSTS and CSRF settings deliberately, following the [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/).

### 13.5 Reverse proxy and TLS

Illustrative `ops/Caddyfile`, copied into the frontend image alongside the built React files at `/srv`:

```caddyfile
{
    email {$TLS_EMAIL}
}
{$APP_HOST} {
    encode zstd gzip
    request_body {
        max_size 6MB
    }
    header {
        X-Content-Type-Options nosniff
        Referrer-Policy same-origin
        X-Frame-Options DENY
        Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
    }
    handle /api/* {
        reverse_proxy api:8000 {
            flush_interval -1
            transport http {
                response_header_timeout 30s
            }
        }
    }
    handle /admin* {
        respond "Not found" 404
    }
    handle {
        root * /srv
        try_files {path} /index.html
        file_server
    }
}
```

Validate against the locked Caddy version and actual frontend: the strict CSP requires external styles/scripts rather than unreviewed inline code. Django admin is deliberately not internet-exposed; production account operations use the restricted app pages or audited management commands. If admin is later enabled, provide its collected static assets, MFA and a private access path through a reviewed change.

Caddy obtains/renews certificates when DNS points correctly and the required challenge ports are reachable; retain its data volume. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https). First verify certificate, redirects and HTTP behavior; then increase HSTS duration gradually. Do not enable preload/includeSubDomains until every affected hostname is ready. Serve fingerprinted JS/CSS with long immutable caching and `index.html` with revalidation/no-cache; add explicit file matchers during T16. API/session pages and evidence remain uncached. Do not allow CDN caching of authenticated responses.

### 13.6 Deploy, migrate and roll back

Release artifacts: exact backend/frontend/PostgreSQL image digests, migration list, schema compatibility range, test/evaluation reports, configuration version without secret values, backup ID, source commit and release approver. Keep the prior manifest and images available locally or in a private registry. Start with a reviewed image archive or approved registry; no registry subscription is necessary for the design. Never rebuild a different image after staging approval.

Use a single locked deployment process; `ops/deploy.sh` must refuse concurrent execution and use `set -euo pipefail`. Its implementation should validate required files, image digests and health, not merely chain commands and declare success.

Future Linux deployment sequence, from `/opt/recall-relay`, after environment/roles/images exist:

```bash
docker compose --env-file release.env -f compose.prod.yaml config --quiet
docker compose --env-file release.env -f compose.prod.yaml pull
docker compose --env-file release.env -f compose.prod.yaml up -d db
```

Before migrating an existing installation: enter maintenance mode for writes, stop new queue claims, drain bounded jobs, make and verify a fresh backup, and record active/unknown external operations. Run migrations once using the **migration role**, never as a startup command in every replica. Supply a restricted migration environment file with only required settings and `DB_USER/DB_PASSWORD` for that role; command-line arguments must not contain passwords.

Define `compose.migrate.yaml` as a separate one-shot service. Its final environment file overrides runtime DB credentials with the migration role; the app's settings validation for `PROCESS_ROLE=migrate` must not require model/email credentials. Do not pass passwords as command arguments.

```yaml
services:
  migrate:
    image: ${APP_IMAGE:?set exact application image digest}
    env_file: [/etc/recall-relay/common.env, /etc/recall-relay/migrate.env]
    environment: {PROCESS_ROLE: migrate}
    command: ["python", "manage.py", "migrate", "--noinput"]
    depends_on:
      db: {condition: service_healthy}
    networks: [internal]
    read_only: true
    tmpfs: [/tmp]
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
```

T16/T18 must create and test this file before using the commands below. The `internal` network and `db` service come from the main production Compose definition.

```bash
docker compose --env-file release.env -f compose.prod.yaml -f compose.migrate.yaml run --rm migrate
docker compose --env-file release.env -f compose.prod.yaml up -d api worker caddy
docker compose --env-file release.env -f compose.prod.yaml ps
curl --fail --silent --show-error https://app.example.com/api/v1/health/ready
```

Replace the placeholder domain. After successful health checks, test login, source timestamps, a synthetic canary case, queue progress and backup timer, then remove maintenance mode. Do not send real customer messages during the smoke test. If the deployment changes the source/model contract, keep AI disabled until that smoke gate passes.

Use expand/contract database migrations: add nullable columns/tables, deploy compatible code, backfill in bounded jobs, enforce constraints after verification, then remove old fields in a later release. Index large tables with an appropriate nonblocking migration where needed; do not put unsupported concurrent-index statements inside an atomic migration. Never use `--fake` to bypass an unexplained production migration failure.

Rollback: stop new work, switch the release manifest to the prior image digests, redeploy compatible code, verify health and queued-work schema compatibility, then resume. Prefer forward corrective migration to destructive reverse migration. If schema/data rollback requires restoring a backup, declare the data-loss window, preserve current evidence for reconciliation and obtain the relevant incident decision. Do not overwrite the only current database as an experiment. A single-VM update may incur brief downtime; this procedure does not claim zero-downtime deployment.

### 13.7 Backup and restoration runbook

`ops/backup.sh` must: take an exclusive backup lock; create a restricted temporary directory; run `pg_dump -Fc` with a noninteractive protected credential file; compute SHA-256; create a manifest with DB/app versions and timestamps; upload dump/checksum/manifest to a unique S3 prefix; verify uploaded size/checksum metadata; record successful completion; remove temporary files only after success. Never print dump contents, connection passwords or signed URLs. Use SSE-S3 encryption at rest and TLS; client-side encryption is a separate enhancement requiring recoverable off-host key management.

Representative PostgreSQL commands, assuming a correctly configured `PGSERVICE` and protected `PGPASSFILE`, a PostgreSQL 17 client, a named output path and a **new disposable restore database**:

```bash
pg_dump --format=custom --no-owner --file=/secure-backups/recallrelay.dump --dbname=service=recallrelay_backup
pg_restore --list /secure-backups/recallrelay.dump
createdb --maintenance-db=service=restore_admin recallrelay_restore_test
pg_restore --exit-on-error --no-owner --no-acl --dbname=service=recallrelay_restore_test /secure-backups/recallrelay.dump
```

The `restore_admin`, `recallrelay_backup` and `recallrelay_restore_test` libpq service definitions must be created by T17 with exact hosts/users/databases and appropriate grants. They are configuration names, not built-in PostgreSQL services. Do not run the restore against the live database. Role grants must be applied separately after restoring without ownership/ACLs. The protected backup directory must have space for the largest dump plus headroom.

Install a systemd timer every four hours, with randomized delay bounded to a few minutes and persistent catch-up; the backup process must finish and upload before the recovery point is counted. During a long-running backup, its snapshot time—not upload completion—defines the recovery point. Alert when the newest verified recovery point approaches six hours; failure that pushes it beyond six hours makes the RPO target unmet until corrected. A second timer performs daily retention/session cleanup; the worker's own scheduler handles application jobs.

Restore sequence:

1. Declare incident, disable write traffic/AI/account email and preserve the current host/disk if feasible.
2. Create an isolated replacement VM/database. Install the recorded runtime versions and approved images. Do not expose it to users yet.
3. Retrieve the latest valid dump/manifest with the separate restore identity, verify checksum, restore roles/schema/data and apply compatible forward migrations only if required.
4. Verify tenant counts, sample cases, approval/hold relationships and every retained referenced S3 object. Reapply deletion tombstones from the protected deletion ledger before access is reopened.
5. Mark pre-crash leased jobs expired, but do not blindly replay external sends or model requests with unknown outcomes. Reconcile them against recorded/provider state. Reset outbox to paused pending review where outcome is uncertain.
6. Invalidate existing sessions; rotate compromised credentials if relevant. Test login, scoped reads and a new synthetic write on the isolated system.
7. Record the actual recovery point, possible lost transactions and duration. Reconcile operational actions with the customer's manual records; an older database cannot undo a physical hold.
8. Switch the static IP/DNS according to the tested replacement procedure, verify HTTPS and independent monitoring, then resume users and controlled jobs. Retain the old system isolated until reconciliation is complete.

A monthly drill must use an independent restore environment, not simply run `pg_restore --list`. RPO/RTO are targets contingent on successful measured restoration and staffed response. The baseline does not cover a whole AWS account/region outage; cross-account/region backups and failover are a new requirement and cost decision.

## 14. Production operations

### 14.1 Observability and records

Use structured JSON logs with timestamp, level, service, release, request/run/job ID, tenant pseudonymous ID, event code, duration and retry count. Exclude credentials, session cookies, reset tokens, full prompts, raw photos, signed URLs and personal correspondence. Disable request-body logging in the proxy. If account/invitation tokens appear in a URL, redact the query and avoid access logging on that route. Access logs are not the audit trail.

Audit events record the human/service actor, action type, target IDs, source/case versions, approval digest, before/after state references, request ID and timestamp. Application permissions make them append-only, but the DB administrator can still alter a normal table; do not describe it as cryptographically tamper-proof. Export daily audit batches and hashes to restricted off-host storage. Stronger WORM retention is a separate contractual requirement that must also be reconciled with deletion policy.

AI traces store prompt/template version, tool names and argument summaries, selected evidence IDs/hashes, model/provider, generation ID, token/cost measurements, validation outcomes and error codes. Full sensitive text is opt-in for a limited debug window with consent and access controls. No recording of hidden model reasoning is required.

### 14.2 Metrics and alerts

| Signal | Alert threshold / response |
|---|---|
| Public HTTPS readiness | Independent 60-second check; alert after repeated failure; verify DNS/TLS/API/DB |
| API 5xx | >2% for 5 minutes, with a minimum sample threshold to avoid one-request noise |
| API p95 latency | >1 second for 10 minutes at normal traffic; inspect slow queries and queue competition |
| Worker heartbeat | Missing >60 seconds; restart/inspect leases; no blind replay |
| Oldest ready job | >2 minutes for 10 minutes; inspect starvation and dependency failure |
| Feed freshness | Warning at 10 hours, stale/block AI proposals at 12 hours |
| Full reconciliation | No successful completed weekly sweep within 8 days |
| Verified backup recovery point | Warning at 5.5 hours; critical if >6 hours; failed backup also alerts immediately |
| Restore drill | Older than 35 days blocks new customer onboarding |
| Disk | Warning >60%, critical >80%; includes DB, logs, images and backup scratch |
| Memory/CPU | Memory >85% sustained or OOM; CPU >80% for 15 minutes; inspect before scaling |
| DB connections | >80% of configured maximum for 5 minutes |
| AI budget | Notify owner at 50/80/100%; cap enforced at 100%; unknown reservations visible |
| Billing mismatch | Actual versus ledger unexplained >$0.50 or 10%, whichever is greater; suspend automatic retries |
| Repeated invalid AI output | >5% across a meaningful rolling sample; disable affected route/version |
| Account email failures | Any repeated invitation/reset failure; inspect SES and feedback mailbox |

Implement a redacted operational health summary so an independent monitor can detect stale worker/backup/feed state without reading cases. Prefer authenticated monitor headers or a restricted endpoint; do not encode secrets into public URLs. Independent HTTPS checks cannot detect every semantic failure; the operational summary and daily review complement them. Test the alert recipient by creating a controlled incident. A monitor on the same VM cannot notify reliably when that VM disappears.

### 14.3 Objectives and ownership

| Responsibility | Named role required before pilot | Routine |
|---|---|---|
| Product/domain decisions | Customer reviewer | Review candidate evidence and operational decisions each working day |
| Service operations | Platform operator | Daily health/backup/feed/spend review; respond in agreed coverage hours |
| Releases/security | Maintainer; second reviewer when available | Review changes, evaluate risks, patch and preserve release evidence |
| Incident communication | Named customer contact + platform operator | Explain affected scope, workarounds and next update time |
| Privacy/retention | Tenant owner + platform operator | Handle access/export/deletion requests and verify purges |
| Budget ownership | Project owner | Review monthly bill and thresholds; explicitly approve increases |

One person may initially hold several roles, but the resulting coverage limit must be disclosed. No service-level agreement beyond demonstrated capacity should be offered. Track the internal 99.5% target separately from customer commitments; planned maintenance counts in the internal measurement. Track source freshness and queue completion separately from HTTP uptime.

### 14.4 Incident procedure

1. Record detection time, symptom, affected tenant/data scope and release version. Classify: security/data integrity; service down; source/model degraded; isolated workflow failure.
2. Contain the affected capability. For wrong tenant access or unintended actions, disable the relevant endpoint/AI and preserve evidence. For model outage, preserve manual mode. For stale feed, block automatic action-ready proposals.
3. Assign an incident owner, check recent deployments, dependency status, resource metrics and known bad jobs. Do not send private logs to an external AI service without the appropriate permission.
4. Use the tested rollback/restore path. Reconcile unknown external results before replay. Keep customer operators aware of actions needing manual confirmation.
5. Verify recovery using the actual end-to-end workflow and a scoped security check, then cautiously re-enable affected features.
6. Record impact, duration, possible data loss, root cause, corrective action and regression test within two working days. Distinguish confirmed facts from hypotheses.

For suspected key compromise: revoke the affected provider/key, disable new calls, rotate dependent secrets, inspect usage and audit, invalidate sessions if needed, and reassess exposure. Do not rotate a key in the environment while leaving old running containers unchanged; deploy the new secret and verify access before removing the old credential where safe.

### 14.5 Maintenance and capacity

Daily: check failed jobs, source age, backup completion, budget reconciliation and security/email alerts. Weekly: dependency advisories, OS updates, storage growth, customer corrections and unresolved cases. Monthly: full restore drill, least-privilege review, invoice reconciliation, model/provider/price checks and support-capacity review. Patch urgent exploitable vulnerabilities promptly through an accelerated tested release.

Upgrade in this order: remove expensive queries/context and unused data; tune indexes/limits; reduce photo/AI concurrency contention; expand VM to 8 GiB if measured; separate PostgreSQL/worker when isolation or availability requires it. Add managed DB/PITR before promising tighter recovery. Add multiple app instances/load balancing only with session/database/job consistency and connection limits verified. A multi-instance API alone does not make a single database highly available.

Investigate when DB size exceeds 10 GiB, inventory exceeds 50,000 rows, active tenants exceed five, queue p95 exceeds 30 seconds, memory regularly exceeds 80%, or support time exceeds four hours/month before customer case support. These are review triggers, not automatic purchases. If availability, legal data residency, SSO, regulated data, private connectivity or emergency response becomes mandatory, redesign before accepting that customer.

## 15. Cost model

### 15.1 Price basis and exclusions

All estimates are **USD/month**, researched 2026-09-27, before tax, foreign-exchange/card fees and labor. They are calculations under stated assumptions, not quotes or spending authorization. Recheck official region/account pricing before purchase. No promotional credits, model free tiers or temporary cloud trials are included in production calculations.

| Component | Basis used | Evidence / caveat |
|---|---|---|
| Lightsail pilot | $24/month Linux IPv4, 4 GiB | [Official pricing](https://aws.amazon.com/lightsail/pricing/) |
| Lightsail larger VM | $44/month Linux IPv4, 8 GiB | Same source; not an automatic capacity guarantee |
| S3 Standard, US East planning rate | $0.023/GB-month first storage tier | [S3 pricing](https://aws.amazon.com/s3/pricing/); confirm selected region/calculator before buying |
| S3 request model | $0.005/1,000 PUT-like operations; $0.0004/1,000 GET-like operations | [S3 pricing examples and requests](https://aws.amazon.com/s3/pricing/); count LIST/HEAD appropriately |
| Lightsail snapshots | $0.05 per stored GB-month | [Snapshot pricing](https://aws.amazon.com/lightsail/pricing/); use aggregate retained billed size, not one disk's capacity |
| SES account email | $0.10/1,000 outbound emails; $0.12/GB outgoing attachment data where applicable | [SES à la carte pricing](https://aws.amazon.com/ses/pricing/); no dedicated IP or marketing add-on |
| OpenRouter | Selected model token rates plus Standard 5.5% fee | [Platform pricing](https://openrouter.ai/pricing/); actual credit purchase/usage records govern billing |
| Monitoring | $13/month planning allowance for a small paid Solo plan | [UptimeRobot pricing](https://uptimerobot.com/pricing/); verify cadence/current checkout; no SMS-credit assumption |
| Domain | $15/year = $1.25/month allowance | Estimate, not a quote for an unchosen domain; [registrar pricing approach](https://www.cloudflare.com/domains/) |
| TLS / application DB license | $0 separate subscription in this design | Caddy certificate automation and PostgreSQL; operating labor still exists |
| CI and registry | $0–$2 low-volume planning allowance | Local tests/builds and transferring a reviewed image are possible; hosted quota eligibility must be verified if chosen |

S3's regional pricing table is dynamic; retain a calculator/export for the actual account at deployment. Do not mistake S3 Tables, Express One Zone or archival rates for S3 Standard. Versioned objects, abandoned uploads, exports and database dumps count toward storage. This design does not add a NAT gateway, load balancer, managed database, paid vector store, paid OCR or separate inference subscription.

### 15.2 AI formula

Planning assumptions per assisted investigation: **20,000 total input tokens and 3,000 total output tokens across all normal calls**, with 80% of that workload at the primary rate and 20% at the fallback rate. Add 20% for retries, schema repair and ordinary overhead. This is an assumption to replace with measured traces; it is not one 20,000-token request, and respects the per-call context bound by splitting only when needed.

```text
primary_case_cost = 20,000 / 1,000,000 × 0.10
                  +  3,000 / 1,000,000 × 0.40
                  = $0.0032

fallback_case_cost = 20,000 / 1,000,000 × 0.40
                   + 3,000 / 1,000,000 × 1.60
                   = $0.0128

blended_case_cost = 0.80 × 0.0032 + 0.20 × 0.0128
                  = $0.00512

budgeted_inference_cost = investigations × 0.00512 × 1.20
                        = investigations × $0.006144

platform_fee_reserve = max($0.80, 0.055 × budgeted_inference_cost)
```

The `$0.80` floor above is a **conservative planning reserve**, not a claim about OpenRouter's minimum fee. Check the actual purchase method and checkout. If returned usage costs already include a charge being modeled, do not add it twice. Track cash paid for credits, credit balance, measured inference consumption and payment/platform fees separately.

At 1,000 investigations, inference is approximately **$6.14**, with `$0.80` fee reserve. At 10,000, inference is **$61.44**, with approximately `$3.38` fee reserve. A hard `$10/month` system inference cap supports the pilot assumptions with headroom, but not the growth scenario. Raising it to, for example, `$100` is a deliberate budget decision after validating demand and usage; it is not authorized by this document.

No vision/audio charges, prompt-cache savings, free models or unmeasured reasoning-token discounts are assumed. Agent loops that consume the full five-attempt maximum on every case may exceed this average model; use the ledger, not the average, for enforcement.

### 15.3 Three scenarios

**Development:** local containers, synthetic/public data, console email, no paid domain/monitor required, AI off for deterministic work. Optional 200 assisted test investigations consume about `$1.23` inference under the formula; add the fee reserve and optional short-lived staging/cloud-storage tests. A practical optional cloud/AI cash envelope is **$5–$10/month**, subject to actual minimum credit purchases. With AI and cloud tests off, incremental provider spend can be $0; laptop/internet/electricity and time are excluded from that cash figure.

**Low-traffic pilot:** 5 tenants/25 users, 1,000 assisted investigations, about 2 GiB actual DB within the 10 GiB cap, 20 GB evidence/source objects including retained versions, 80 GB backup objects, 20,000 write-like S3 operations and 100,000 read-like operations. Assume aggregate retained VM snapshots consume 40 GB, 1,000 account emails, and 50 GB VM transfer/month. Six dumps/day for seven days plus 23 older daily dumps is about 65 retained dumps; averaging roughly 1 GB each fits the 80 GB backup allowance with headroom. Measure real compression/retention.

**Illustrative growth:** 20 tenants/100 users and 10,000 assisted investigations, 150 GB evidence/versions, 400 GB backup objects, 200,000 write-like and 1,000,000 read-like operations, aggregate snapshots 160 GB, 5,000 account emails and 500 GB VM transfer. It uses an 8 GiB VM for arithmetic only. These tenant/data volumes exceed the initial acceptance envelope and require new load/isolation/operations tests; no capacity claim is made.

| Monthly item | Low-traffic pilot | Illustrative growth | Calculation / limitation |
|---|---:|---:|---|
| VM + self-managed DB + worker | $24.00 | $44.00 | No separate DB compute invoice |
| Evidence/source S3 storage | $0.46 | $3.45 | 20 or 150 GB × $0.023 |
| Off-host DB backup storage | $1.84 | $9.20 | 80 or 400 GB × $0.023 |
| S3 requests | $0.14 | $1.40 | PUT-like + GET-like counts above |
| VM snapshot allowance | $2.00 | $8.00 | 40 or 160 GB × $0.05; optional convenience beyond logical backups |
| OpenRouter inference | $6.14 | $61.44 | Formula above, including 20% workload overhead |
| OpenRouter fee reserve | $0.80 | $3.38 | Planning reserve; reconcile actual payment fees |
| External monitoring | $13.00 | $13.00 | One operator/small monitor set; team/on-call needs may cost more |
| Account emails | $0.10 | $0.50 | 1,000 or 5,000 × $0.10/1,000 |
| Email-data rounding reserve | $0.01 | $0.02 | Small messages; no attachment-heavy workflow |
| Domain amortization | $1.25 | $1.25 | $15/year assumption; paid annually |
| Network/restore-transfer reserve | $1.00 | $5.00 | Allowance, not a quoted unit tariff |
| Ephemeral staging/restore tests | $3.00 | $6.00 | Short-lived VM/storage reserve; delete unused resources deliberately |
| CI/image distribution reserve | $2.00 | $2.00 | Allowance; can be lower with local builds |
| **Modeled total** | **$55.74** | **$158.64** | Rounding to cents; tax/labor excluded |
| **Planning envelope** | **$55–$65** | **$155–$185** | Growth still requires capacity and support approval |

VM network usage is assumed below the selected bundled transfer allowance; it is **not unlimited**. Same-region S3 transfer rules and Lightsail's own transfer accounting are distinct. Transfers to other regions, public endpoints, direct S3 client downloads, backup retrieval and failed traffic can change charges. Review the actual usage report and current terms. [Lightsail transfer FAQ](https://aws.amazon.com/lightsail/faq/), [S3 transfer FAQ](https://aws.amazon.com/s3/faqs/). The reserve is for uncertainty; it does not cap the provider bill.

The low-traffic total uses `$6.14` rounded inference; the unrounded arithmetic is approximately `$55.744`. Growth sums to `$158.64` using the rounded fee reserve. VM snapshots are a small recovery-time reserve: retain them around host upgrades only within the budget, and remove this optional line if rebuilding the host demonstrably meets the recovery target with less total cost. They do not replace consistent PostgreSQL dumps. A permanent second staging VM would add its full monthly cost; the estimate assumes short-lived staging/restore exercises, not a permanently running identical environment.

### 15.4 Free allowances versus paid dependencies

The prototype can run locally without buying hosted services. A public demo may use eligible free allowances with visibly limited reliability, but it is a different operating mode. Production here pays for always-on compute and external monitoring and meters storage/model/email usage. Government-source access is public; that does not imply a contractual API uptime guarantee.

Existing CI, registry or monitoring free allowances may reduce spend, only after terms/quotas meet the actual use. Do not assume a “personal projects” or “hobby” allowance authorizes a commercial customer's workload. No estimate relies on sleeping free web services, an idle-paused database, an unlimited free model, expiring trial credits or a home laptop remaining online continuously.

### 15.5 Where to save and where to spend

Good savings: delay voice/3D; use deterministic matching; retrieve fewer relevant passages; cache public validated extraction; stop redundant agent loops; keep one codebase/database; expire unneeded versions/logs; make staging ephemeral; keep images optimized; use object storage rather than an extra block volume for evidence.

Risky savings: removing tested backups, skipping tenant isolation/MFA, sharing production secrets with CI forks, using a model provider that violates data policy, disabling source checks, removing independent monitoring or assuming the developer is always available. Cutting those changes the product's readiness, not merely its bill.

The largest early cost is engineering and operating attention. At an illustrative $15/hour, 2–4 maintenance hours add `$30–$60/month` before customer case support. Development at 280–490 hours would represent `$4,200–$7,350` at that assumed rate, but this is opportunity-cost arithmetic, not a vendor quote or a forecast of the learner's paid earning rate. Product revenue, payment collection, tax treatment and customer acquisition are unvalidated and excluded.

## 16. Launch and continuity

### 16.1 Production readiness checklist

Every unchecked item below is outstanding. Passing a section requires linked evidence, an owner and date; generating a file is not enough.

**Scope and users**

- [ ] One category, source coverage and supported identifiers are agreed with the pilot customer.
- [ ] Real notices, synthetic inventory and simulated/real physical actions are distinctly labeled.
- [ ] Customer reviewer, operator, support coverage and escalation contact are named.
- [ ] No-match wording and limitations are visible; no autonomous clearance/disposal promise exists.
- [ ] Data processing, retention, deletion and AI permissions are understood and accepted.

**Security and application correctness**

- [ ] Accounts, MFA, recovery, revocation and admin access pass tests.
- [ ] Cross-tenant access fails for every endpoint, tool, export and object download.
- [ ] Approval/version/digest checks and idempotency survive concurrency and timeouts.
- [ ] Uploaded files, CSV exports, model output and external URLs are constrained.
- [ ] Runtime credentials are least-privilege, server-side, rotated and absent from images/logs.
- [ ] Database migrations and runtime grants are correct; secrets are outside the repository.

**Data and AI**

- [ ] CPSC filters, historical coverage, schema and revision handling are verified against current behavior.
- [ ] Source freshness alerts and stale-data behavior are exercised.
- [ ] Deterministic baseline and held-out agent evaluations meet thresholds with recorded limitations.
- [ ] Selected model routes support tools/schema/privacy settings in actual account tests.
- [ ] Invalid references, injection, cancelled work and budget exhaustion safely hand off.
- [ ] Budget reservations, unknown billing and actual-cost reconciliation work under concurrency.

**Deployment and operations**

- [ ] Same immutable images passed staging and are recorded for production.
- [ ] HTTPS/DNS, private ports, host updates, persistent volumes and health checks are verified.
- [ ] SES sender/production status and account-recovery emails work.
- [ ] Backup cadence is active and a separate restore drill meets the stated recovery targets.
- [ ] Deletion policy includes object versions, caches, backups and restore tombstones.
- [ ] Independent alert delivery, worker/backup/source monitoring and rollback are tested.
- [ ] Monthly budget, usage assumptions, tax/FX exclusions and growth triggers are accepted.
- [ ] A named person signs the scoped release record; no unsupported high-availability claim is made.

### 16.2 Milestone acceptance record

| Milestone | Demonstrable outcome | Evidence to retain |
|---|---|---|
| M1 | One complete deterministic synthetic-stock investigation in browser | Walkthrough, saved case/audit, duplicate/stale approval tests |
| M2 | Current source ingestion and durable, secure evidence workflow | Feed/revision fixtures, worker crash test, storage and identity tests |
| M3 | Useful bounded assistant that passes held-out checks | Baseline comparison, costs, critical-error review, E2E/accessibility results |
| M4 | Reproducible staging, backup restore and rollback | Image digests, migration results, measured recovery and alerts |
| M5 | Small supervised customer pilot | Scope acceptance, real operating owner, readiness signature, observed metrics |

Do not use deployment alone as the definition of M5. Do not interpret a simulated supplier reply, model response or local hold record as real external execution. A recorded demo is labeled as a recording, and a manually triggered source refresh is not described as continuous monitoring.

### 16.3 Known risks and unresolved decisions

| Decision / risk | Current assumption | Resolution required |
|---|---|---|
| Exact category and first buyer | Provisional portable-heater category | User/customer selects before freezing release data |
| Customer demand and usable inventory | Unvalidated | Observe representative investigations and obtain permitted data |
| Domain expertise | Human review required; no expert retained by this guide | Named competent reviewer before customer use |
| Public-feed coverage and amendments | Documented API, exact behavior still to test | Contract tests and historical coverage verification |
| CPSC/third-party media rights | Link public notices; do not assume all images are redistributable | Review intended reuse before public packaging |
| Model quality and endpoint eligibility | Candidate routes only | Account-level privacy/schema/tool tests and held-out evaluation |
| Full dependency compatibility | Official major-line compatibility checked | Resolve locks, build Linux images and execute tests |
| Budget and region | US-hosted supervised pilot, $55–$65/month target | User accepts scope/budget before any purchase |
| Monitoring checkout | Small paid Solo allowance | Confirm exact price/cadence, alert features and operator access |
| S3 dynamic regional price | Published planning basis | Save current region/account calculator quote before deployment |
| Customer recovery expectations | Six-hour RPO; four-hour restore after response begins | Accept or fund tighter backup/response architecture |
| One-person support | Business-hours only | Define coverage and fallback operator; avoid urgent-service commitments |
| Growth architecture | Larger VM used only for cost illustration | New tests; managed DB/HA design if requirements change |
| Voice | Deferred | Demonstrated demand, privacy-compatible route, cost and accuracy test |

If no customer or domain reviewer is available, complete M1–M4 as an honestly labeled engineering demonstration. That remains valuable for learning and portfolio evidence without asserting customer-ready recall operations.

### 16.4 Decision log template

Create one file per material decision in `docs/architecture-decisions/`:

```markdown
# ADR-NNNN: Specific decision title
Date:
Status: proposed | accepted | superseded
Owner:
Context and explicit requirement:
Options considered:
Decision and scope:
Evidence and source verification dates:
Expected cash cost and maintenance effort:
Security, privacy and operational consequences:
Assumptions and change triggers:
Verification required:
Observed result and evidence links:
Rollback or reversal path:
Supersedes / superseded by:
```

Initial decisions to record: CPSC-only category scope; text-first Jarvis-style interface; Django modular monolith; PostgreSQL queue; human-approved internal actions; OpenRouter-only hosted AI; no automatic supplier integration; Lightsail/S3 pilot; six-hour recovery point; paid external monitoring. The category and budget entries stay **proposed** until the appropriate user/customer decisions are made.

### 16.5 Handoff and document maintenance

`docs/implementation-status.md` should record current milestone/task, implemented files, commands actually run, exact results, blocked items, model/config versions, remaining questions and the next smallest useful task. Keep separate columns for **designed**, **implemented**, **tested locally**, **tested in staging**, **deployed** and **observed with a customer**. A checkmark in one column does not fill the others.

Before another engineer or AI coding agent continues:

1. Read this guide, accepted ADRs, implementation status and the latest release/incident record.
2. Inspect the current repository and uncommitted changes; preserve unrelated work.
3. Verify installed versions and the last passing test evidence; do not infer success from planned commands.
4. Identify one bounded next task and its acceptance criterion; implement against the existing service contracts.
5. Update API schema, migration notes, tests and this guide in the same change when behavior changes.
6. Record actual test output summaries, known limitations and any external actions separately. Never invent a deployment, payment, customer approval or source verification.

Review this guide after every material architecture/policy change and at least monthly during operation. Refresh pricing before procurement and when a bill changes; refresh provider policy/model support before changing routes. Replace provisional assumptions with measured facts, preserving the original decision history. Keep customer secrets and private evidence out of shared documentation.

### 16.6 Documentation verification and remaining work

This guide provides a coherent design, official-source research, contracts, ordered implementation work, test gates, deployment/restore procedures and explicit cost assumptions. It is not a generated claim that an application exists or is production-ready.

Delivery checks completed on 2026-09-27: all 16 numbered sections and 22 implementation tasks are present; each task has prerequisites, files, steps, commands/examples, outcome, verification, common failures and subsequent dependencies. Internal contents anchors resolve. JSON and YAML examples parse, and Python examples pass syntax parsing. Cost-table arithmetic reconciles to $55.74 and $158.64. A targeted secret-pattern scan found no real credential patterns; environment values remain placeholders. Manual review aligned the four-hour backup cadence with the six-hour RPO and made all provider retries application-controlled. Mermaid diagrams were authored and inspected as text, not rendered in a deployed application.

These are **documentation checks**. They do not certify a resolved dependency lock, executable shell deployment, working CPSC integration, eligible OpenRouter route, Docker deployment, customer-safe matching or restored database. Those are implementation and launch gates above.

**First next build task:** T00, followed by the deterministic M1 vertical slice. Add the assistant only after the evidence-and-approval workflow works without it.
