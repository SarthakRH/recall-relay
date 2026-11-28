# Local Backup and Restore Runbook (T17 Preparation)

This runbook documents the bounded local backup-and-restore recovery checkpoint for Recall Relay based on commit `3455b4451b4e5f0562bd3015c9ab2395956dc21a` and T17 requirements. It defines a verified, reproducible procedure for taking consistent snapshots of the PostgreSQL database and private object storage, restoring them into isolated target locations with external services disabled, validating restored integrity, and proving that worker health probes and storage mismatch checks detect failures.

> [!IMPORTANT]
> **Boundary Notice:** This runbook documents **demonstrated local recovery** using synthetic data on a local Docker host. It explicitly distinguishes local verification from unverified production backups, retention schedules, off-site replication, and disaster recovery.

---

## 1. Demonstrated Local Recovery vs. Production Architecture

| Capability | Demonstrated Local Recovery (T17 Checkpoint) | Production Architecture (Future / Unverified) |
|---|---|---|
| **Data Scope** | Synthetic test data only (1 tenant, 1 user, 1 case, 1 photo, 4 inventory items, 1 job) | Production multi-tenant database at scale (GiB/TiB) |
| **Database Snapshot** | `pg_dump -Fc` (custom format) to local container filesystem | Managed RDS / Lightsail automatic snapshots + WAL archiving |
| **Object Storage Snapshot** | Atomic directory copy of `/app/.local-storage` to local host folder | S3 Versioning, Object Lock, Cross-Region Replication |
| **Consistency Procedure** | Coordinated writer quiescence (`compose stop api worker`) followed by snapshot | Continuous WAL archiving + S3 multipart upload consistency |
| **Restore Isolation** | Distinct disposable DB (`recallrelay_restored`) & volume (`t17_restore_storage`) | Isolated recovery VPC / staging environment |
| **Restoration Gates** | AI disabled (`AI_ENABLED=false`), scheduler disabled (`CPSC_SCHEDULE_ENABLED=false`), external email disabled (`locmem`), workers dormant | Automated break-glass provisioning scripts with smoke test gating |
| **Point-in-Time Recovery** | Snapshot timestamp boundary only | Sub-minute RPO via continuous WAL archiving (PITR) |
| **Disaster Recovery** | Single local Docker daemon | Multi-AZ / Multi-region failover runbooks |

---

## 2. Documented Consistency & Backup Procedure

To guarantee referential consistency between PostgreSQL records (e.g. `cases_photoevidence.object_sha256`) and the immutable files in private object storage:

1. **Quiesce Write Traffic:** Stop all API and background worker processes (`docker compose -f compose.recovery.yaml stop api-source worker-source`) so no job transitions, photo uploads, or derivatives are in flight.
2. **PostgreSQL Custom-Format Dump:** Execute `pg_dump --format=custom --no-owner` against the source database. PostgreSQL uses a single transaction snapshot (`REPEATABLE READ`).
3. **Copy Object Storage:** Copy all contents of `/app/.local-storage` (preserving subdirectories `evidence/objects` and `photo-quarantine/objects`) to the backup directory.
4. **Compute Checksums:** Calculate cryptographic SHA-256 checksums for the database dump file and every object storage file.
5. **Generate Manifest & Inventory:** Write `manifest.json` and `SHA256SUMS` documenting:
   - UTC backup timestamp
   - Source database name
   - Dump file name, byte size, and SHA-256
   - Array of all object keys, relative paths, byte sizes, and SHA-256 hashes
   - Stated consistency procedure and non-production notice.

---

## 3. Step-by-Step Recovery Execution Sequence

### Step 3.1: Verify Backup Checksums
```bash
# Verify database dump checksum
sha256sum -c SHA256SUMS

# Verify dump table-of-contents readability
docker exec <db_container> pg_restore --list /tmp/recallrelay_t17.dump
```

### Step 3.2: Provision Restore Target Database
```bash
# Start restore target database container on isolated volume
docker compose -f compose.recovery.yaml up -d db-restore

# Create restore database and application role
docker exec <db_restore_cid> psql -U postgres -d postgres -c \
  "CREATE ROLE recallrelay_app LOGIN PASSWORD 'synthetic-t17-restore-app-pw';"
docker exec <db_restore_cid> psql -U postgres -d postgres -c \
  "CREATE DATABASE recallrelay_restored OWNER postgres;"
```

### Step 3.3: Restore Database Dump & Apply Grants
```bash
# Copy dump into restore container
docker cp .t17-backup/recallrelay_t17.dump <db_restore_cid>:/tmp/recallrelay_t17.dump

# Restore schema and data with strict error exiting
docker exec <db_restore_cid> pg_restore --exit-on-error --no-owner --no-acl \
  -U postgres -d recallrelay_restored /tmp/recallrelay_t17.dump

# Grant DML permissions on public schema to application role
docker exec <db_restore_cid> psql -U postgres -d recallrelay_restored -c \
  "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO recallrelay_app; \
   GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO recallrelay_app; \
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO recallrelay_app; \
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO recallrelay_app;"
```

### Step 3.4: Restore Object Storage Hierarchy
```bash
# Copy storage hierarchy into restore volume
docker compose -f compose.recovery.yaml run --rm -T --no-deps \
  -v "$(pwd)/.t17-backup:/backup:ro" \
  --entrypoint sh api-restore -c \
  "cp -a /backup/storage/. /app/.local-storage/ && find /app/.local-storage -type f | wc -l"
```

### Step 3.5: Recover Leases Only After Original Workers Are Stopped

Before touching restored leases, **stop or externally fence every original worker** (including workers on other hosts), disable source writes, and keep restored workers/schedulers dormant. Never allow original and restored workers to act concurrently. The command cannot discover remote workers; its required flag is an explicit operator attestation, not proof of shutdown. The local exercise checks its owned source API/worker and restored worker containers are not running before supplying it.

```bash
# Original workers must already be stopped/fenced; restored workers remain stopped.
# Run with the RESTORE target configuration, never against the live database.
docker compose -f compose.recovery.yaml run --rm -T --no-deps \
  --entrypoint python api-restore manage.py recover_stopped_jobs --original-workers-stopped
```

The command preserves queue attempt/event history and revokes old lease tokens. Ordinary interrupted jobs follow the existing expiry/backoff/dead-at-cap path. All interrupted `assistant.case_run` jobs are conservatively made terminal (`restore_worker_lost`), even if attempts remain, then closed through T12's existing `reconcile_run`. There is no automatic model replay: known charges stay charged; dispatched/sending requests become unknown and retain their original reservations; existing unknown reservations stay reserved. Only provably unsent reservations may settle at zero. A fresh assistant investigation requires an explicit linked new run, and authoritative usage receipts remain necessary to resolve unknown cost.

If recovery stops between job invalidation and accounting reconciliation, repeat the same command before starting workers. It also reconciles terminal jobs left by that previous pass. Busy/incomplete reconciliation exits with an error; keep workers stopped and rerun after resolving contention. Do not replace this operation with a blanket SQL update, reset attempt counters, or treat an unknown request as unbilled. Review other uncertain external effects/outbox separately before resuming their jobs; this local exercise does not implement external email.

### Step 3.6: Start Restored API (Safeguarded Configuration)
Start API with external dependencies disabled:
- `AI_ENABLED: "false"`
- `CPSC_SCHEDULE_ENABLED: "false"`
- `EMAIL_BACKEND: django.core.mail.backends.locmem.EmailBackend`
- Worker containers remained stopped / dormant.

```bash
docker compose -f compose.recovery.yaml up -d api-restore
```

### Step 3.7: Start Only Explicitly Required Worker
```bash
# Run 1-slot worker with exit-when-idle and no scheduler
docker compose -f compose.recovery.yaml up -d worker-restore

# Verify worker exits with code 0 once idle without replaying completed work
docker compose -f compose.recovery.yaml ps -a worker-restore
```

### Step 3.8: Cleanup Disposable Resources
```bash
# Clean up disposable containers, networks, and volumes
docker compose -f compose.recovery.yaml down -v --remove-orphans
```

---

## 4. Observed Verification Results & Durations

The original pre-repair exercise (`ops/t17_recovery_exercise.py`) was reported executed on local Docker Desktop: all 37 automated assertions passed. The lease-recovery and heartbeat repairs below were verified separately by focused tests; that historical 37/37 report does not verify the repaired container exercise, which has not been rerun.

### Checkpoint Results Summary (37 / 37 PASS)

| Phase | Check Description | Result | Details |
|---|---|---|---|
| **Phase 1: Seed & Process** | Seed synthetic smoke data | **PASS** | Tenant `smoke-tenant`, Case opened |
| | Upload synthetic photo | **PASS** | Multipart upload accepted |
| | Worker process photo | **PASS** | Sanitized PNG derivative status `READY` (12.3s) |
| | Download derivative | **PASS** | 77 bytes image/png |
| | Attach photo as evidence | **PASS** | Evidence created with idempotency key |
| **Phase 2: Backup** | pg_dump custom format | **PASS** | Custom format dump created |
| | Dump copied to host | **PASS** | 256,399 bytes |
| | Storage objects backup | **PASS** | Preserved relative hierarchy |
| | Manifest & SHA256SUMS | **PASS** | Generated cryptographic catalog |
| **Phase 3: Integrity** | Verify dump SHA-256 | **PASS** | Matches manifest checksum |
| | Verify dump TOC | **PASS** | 583 entries readable |
| **Phase 4: Restore** | pg_restore execution | **PASS** | Clean exit (code 0) into `recallrelay_restored` |
| | Storage objects restored | **PASS** | Exact file count and permissions |
| **Phase 5: Validation** | Leased jobs safeguard | **PASS** | Reset orphaned leased jobs |
| | Restored authentication | **PASS** | Session login with CSRF token |
| | Restored memberships | **PASS** | Active membership for `operator@smoke.test` |
| | Entity row counts | **PASS** | Tenants: 1, Users: 1, Memberships: 1, Cases: 1, Evidence: 1, Photos: 1, Inventory: 4, Jobs: 1, JobEvents: 3 |
| | Photo object integrity | **PASS** | Restored file SHA-256 matches DB recorded `object_sha256` |
| | Restored content read | **PASS** | HTTP 200, derivative bytes match pre-backup bytes |
| | Restored job state | **PASS** | 1 job in `succeeded` status |
| **Phase 6: Detection** | Corrupted object detection | **PASS** | Storage raised `ObjectMismatch` -> API returned **HTTP 503 PhotoUnavailable** |
| | Missing object detection | **PASS** | Storage raised `MissingObject` -> API returned **HTTP 503 PhotoUnavailable** |
| | Object recovery from backup | **PASS** | Restoring good bytes returns HTTP 200 immediately |
| **Phase 7: Worker Health** | Stopped worker detection | **PASS** | Missing heartbeat file returns exit code 1 (unhealthy) |
| | Stale heartbeat detection | **PASS** | >15s heartbeat returns exit code 1 (unhealthy) |
| | Stuck slot detection | **PASS** | Silence >45s returns exit code 1 (unhealthy) |
| | Healthy worker report | **PASS** | Active worker with valid PID and fresh heartbeat returns exit code 0 |
| **Phase 8: Worker Run** | Worker exit-when-idle | **PASS** | Processed idle queue and exited cleanly with code 0 |
| | No work replayed | **PASS** | Completed jobs: 1, Uncompleted: 0 (no replay) |
| **Phase 9: Teardown** | Disposable cleanup | **PASS** | Containers, networks, volumes removed |

### Observed Phase Durations
- **Source DB readiness & migrations:** 12.1s
- **Seeding & synthetic photo processing:** 15.3s
- **Consistent backup creation:** 1.1s
- **Target restoration (DB & Storage):** 7.8s
- **Restored data & API validation:** 8.6s
- **Corruption & missing object tests:** 2.6s
- **Worker health probe tests:** 4.4s
- **Idle worker execution:** 3.8s
- **Teardown:** 1.6s
- **Total End-to-End Duration:** **56.2s**

---

## 5. Explicit Limitations & Remaining Gaps

The following capabilities are deliberately outside the scope of this local checkpoint and remain unverified:

1. **Production Infrastructure:** No AWS Lightsail instance provisioning, S3 bucket creation, SES email integration, or production domain DNS binding.
2. **Off-site Backup Replication:** No automated sync of dump files or storage objects to off-host or off-region cloud storage.
3. **Retention & Lifecycle Policies:** No automated pruning of historical backups, snapshot retention rules, or compliance archival.
4. **Point-in-Time Recovery (PITR):** No PostgreSQL WAL archiving (`archive_command` / `pg_wal`) or continuous incremental replication. Recovery is bounded to snapshot points.
5. **Scale Testing:** Exercise executed against synthetic fixtures; performance and memory under multi-gigabyte databases or high-concurrency photo workloads are not verified.
6. **Automation Scheduling:** No cron job or systemd timer configured on the host for periodic automated execution.

## Worker health after the bounded repair (2026-10-29)

Slot activity is refreshed between jobs and after each **successful fenced lease renewal** from the runner's independent heartbeat connection. A long-running job therefore stays healthy while it owns and renews its lease. Renewal failures or a dead heartbeat thread cannot refresh activity. Both producer and probe use `max(45 seconds, 3 × configured heartbeat interval)` for slot silence; the probe still rejects stale process files (>15s), dead PIDs, empty slot activity and unhealthy status. Slot silence uses monotonic time.

This is a liveness/lease-renewal signal, not proof of useful handler progress. A handler deadlock whose independent renewal thread continues successfully is indistinguishable from a legitimate long call by this probe; existing handler deadlines and operational inspection remain necessary. Compose does not automatically restart a container merely because it becomes unhealthy.
