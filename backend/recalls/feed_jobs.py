"""T06 job kinds for CPSC ingestion. Fetching runs outside the fence; all effects inside `ctx.commit()`.

- `cpsc.refresh`: incremental, from the stored watermark minus 48 hours through `today` (the
  payload's `today`, else the UTC date of the schedule slot). No watermark: dead, bootstrap first.
- `cpsc.bootstrap`: one explicit range of at most 31 days; on success it sets the first watermark.
- `cpsc.reconcile`: one explicit historical batch of at most 31 days; records coverage only.

Retries: transport failures (timeout, network, non-200) raise `TransientFeedError` and follow T06's
backoff (3 attempts). Data failures (HTML, schema change, out-of-window, oversized day) go
straight to dead; an operator can requeue with `retry_job`. Every failure is recorded as a failed
`FeedRun` first, and none advances the watermark or freshness.
"""

from datetime import date, datetime, timedelta

from django.utils import timezone

from jobs.models import Job
from jobs.queue import PermanentJobError
from jobs.registry import register
from recalls import cpsc_client, feed
from recalls.cpsc_staging import RECONCILIATION_BATCH_DAYS, PlanError, plan_incremental, plan_reconciliation
from recalls.models import FeedRun

REFRESH_KIND = "cpsc.refresh"
BOOTSTRAP_KIND = "cpsc.bootstrap"
RECONCILE_KIND = "cpsc.reconcile"
CPSC_KINDS = (REFRESH_KIND, BOOTSTRAP_KIND, RECONCILE_KIND)


class TransientFeedError(RuntimeError):
    """A fetch failed for a reason that may clear (T06 retries it with backoff)."""


def transport_factory():
    """The HTTP transport for feed jobs. Tests replace this with a fake; nothing else does."""
    return cpsc_client.UrllibTransport()


def refresh_dedupe_key(today: date) -> str:
    return f"cpsc-refresh:{today.isoformat()}"


def range_dedupe_key(kind: str, plan_id: str) -> str:
    return f"{kind}:{plan_id}"


def _day(value, name) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise PermanentJobError("invalid_payload", f"{name} must be YYYY-MM-DD") from exc


def range_plan(first_day: date, last_day: date):
    """One batch of at most 31 one-day windows, or PlanError."""
    plans = plan_reconciliation(first_day, last_day)
    if len(plans) != 1:
        raise PlanError(
            "range_too_large", f"one job covers at most {RECONCILIATION_BATCH_DAYS} days; split the range"
        )
    return plans[0]


def _run(ctx, plan, kind) -> dict:
    job = Job.objects.get(pk=ctx.lease.job_id)
    fetched = feed.fetch_plan(plan, kind, transport=transport_factory(), before_request=ctx.check)
    if not fetched.batch.completed:
        ctx.check()  # A worker whose lease was taken over records nothing.
        feed.record_failed_run(fetched, job=job, attempt=ctx.lease.attempt)
        code = fetched.batch.error_code or "unknown"
        if code in feed.TRANSIENT_CODES:
            raise TransientFeedError(code)
        raise PermanentJobError(f"cpsc_{code}"[:60])
    with ctx.commit() as tx:
        tx.result = feed.persist_completed(fetched, job=job, attempt=ctx.lease.attempt)
    return tx.result


@register(REFRESH_KIND)
def refresh_job(ctx):
    payload = ctx.payload
    if payload.get("today"):
        today = _day(payload["today"], "today")
    elif payload.get("slot"):
        today = datetime.fromisoformat(payload["slot"]).date()
    else:
        raise PermanentJobError("invalid_payload", "today or slot is required")
    watermark = feed.ensure_state().watermark
    try:
        plan = plan_incremental(watermark, today)
    except PlanError as exc:
        raise PermanentJobError(exc.code, str(exc)) from exc
    return _run(ctx, plan, FeedRun.Kind.INCREMENTAL)


def _range_job(ctx, kind):
    first = _day(ctx.payload.get("first_day"), "first_day")
    last = _day(ctx.payload.get("last_day"), "last_day")
    if last > timezone.now().date() + timedelta(days=1):
        raise PermanentJobError("range_in_future")
    try:
        plan = range_plan(first, last)
    except PlanError as exc:
        raise PermanentJobError(exc.code, str(exc)) from exc
    return _run(ctx, plan, kind)


@register(BOOTSTRAP_KIND)
def bootstrap_job(ctx):
    return _range_job(ctx, FeedRun.Kind.BOOTSTRAP)


@register(RECONCILE_KIND)
def reconcile_job(ctx):
    return _range_job(ctx, FeedRun.Kind.RECONCILIATION)
