"""Built-in job kinds. Business effects run inside `ctx.commit()`, fenced by the lease token."""

import time

from rest_framework.exceptions import APIException

from accounts.models import Membership
from common.scoping import TenantContext
from jobs.models import Job
from jobs.payloads import screening_dedupe_key
from jobs.queue import PermanentJobError, enqueue
from jobs.registry import register


class Interrupted(Exception):
    """Raised by a handler that stops at a safe point during worker shutdown."""


def tenant_context_for(job: Job) -> TenantContext:
    """Rebuild the requester's context. A revoked or deactivated requester stops the job (T07)."""
    membership = (
        Membership.objects.select_related("tenant", "user")
        .filter(
            tenant_id=job.tenant_id, user_id=job.created_by_id, revoked_at__isnull=True, user__is_active=True
        )
        .first()
    )
    if membership is None:
        raise PermanentJobError("requester_no_access")
    return TenantContext(user=membership.user, tenant=membership.tenant, membership=membership)


def _api_code(exc: APIException) -> str:
    codes = exc.get_codes()
    return codes if isinstance(codes, str) else "invalid"


@register("inventory.commit_import")
def commit_import_job(ctx):
    from inventory.services import commit_import

    job = Job.objects.select_related("tenant").get(pk=ctx.lease.job_id)
    tenant_ctx = tenant_context_for(job)
    payload = ctx.payload
    try:
        with ctx.commit() as tx:
            summary = commit_import(
                tenant_ctx,
                payload["import_id"],
                expected_file_sha256=payload["expected_file_sha256"],
                expected_mapping_sha256=payload["expected_mapping_sha256"],
                exclude_invalid_rows=payload["exclude_invalid_rows"],
            )
            enqueue(
                "cases.screen_inventory",
                {"import_id": payload["import_id"]},
                tenant=job.tenant,
                actor=job.created_by,
                dedupe_key=screening_dedupe_key(payload["import_id"]),
            )
            tx.result = summary
    except APIException as exc:  # Conflicts, row errors, missing import or role: invalid, never retried.
        raise PermanentJobError(_api_code(exc)) from exc
    return tx.result


@register("cases.screen_inventory")
def screen_inventory_job(ctx):
    from cases.services import screen_inventory

    job = Job.objects.get(pk=ctx.lease.job_id)
    tenant_ctx = tenant_context_for(job)
    try:
        with ctx.commit() as tx:
            outcomes = screen_inventory(tenant_ctx)
            tx.result = {
                "items_screened": len(outcomes),
                "candidates": sum(len(o.candidates) for o in outcomes),
            }
    except APIException as exc:
        raise PermanentJobError(_api_code(exc)) from exc
    return tx.result


@register("maintenance.run")
def maintenance_job(ctx):
    from jobs.maintenance import run_once

    return run_once(worker=ctx.lease.worker)


@register("synthetic.sleep")
def synthetic_sleep(ctx):
    """Synthetic job for queue tests and drills: sleeps in steps, then records its result fenced."""
    seconds = float(ctx.payload.get("seconds", 0))
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        ctx.check()
        if ctx.stop_event.is_set() and ctx.payload.get("interruptible", True):
            raise Interrupted()
        time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    if ctx.payload.get("fail") == "permanent":
        raise PermanentJobError("synthetic_invalid")
    if ctx.payload.get("fail") == "transient":
        raise RuntimeError("synthetic transient failure")
    with ctx.commit() as tx:
        tx.result = {
            "marker": ctx.payload.get("marker"),
            "attempt": ctx.lease.attempt,
            "worker": ctx.lease.worker,
        }
    return tx.result
