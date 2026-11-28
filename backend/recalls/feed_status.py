"""Feed status for members (master guide §7.7 step 8, §2.1, §14.2).

Kept separate on purpose, because each answers a different question:
- `retrieval`: when the recent windows were last verified (incremental or bootstrap run).
  Warning after 10 hours, stale after 12, and `never` before the first success.
- `coverage`: which LastPublishDate days have been fetched completely by any succeeded run.
  It never claims complete history; days outside the listed ranges are unknown.
- `screening`: this workspace's completed screening work. Whole-inventory screening jobs and
  completed publication fan-outs count; a fan-out counts only once its final batch committed, so
  a global root job or first batch never makes an incomplete fan-out look screened. `behind_feed`
  is true while any current publication's fan-out, or this workspace's own screening job, is
  unfinished.
A failed run is reported as the last attempt only; it never changes freshness or coverage.

Automated action-ready proposals do not exist yet (every proposal is drafted by a human
reviewer), so `automated_proposals_permitted()` returns False unconditionally. A future automation
must call it at the point where it creates a proposal; it then also requires a fresh feed.
"""

from datetime import date, datetime, timedelta

from django.db.models import Max, Q
from django.utils import timezone

from jobs.models import Job
from recalls.feed import SOURCE
from recalls.feed_jobs import CPSC_KINDS
from recalls.models import FeedRun, FeedState, Recall, RecallPublication, RecallRevision

WARNING_AFTER = timedelta(hours=10)
STALE_AFTER = timedelta(hours=12)
INVENTORY_SCREENING_KIND = "cases.screen_inventory"
AUTOMATED_PROPOSALS_IMPLEMENTED = False  # No code path creates proposals automatically yet.
clock = timezone.now  # Replaced in tests to age the feed without touching the global clock.


def _iso(value):
    return value.isoformat() if value else None


def run_summary(run: FeedRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": str(run.id),
        "kind": run.kind,
        "status": run.status,
        "first_day": _iso(run.first_day),
        "last_day": _iso(run.last_day),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "error_code": run.error_code or None,
        "failed_window": _iso(run.failed_window),
        "windows_fetched": run.counts.get("windows_fetched"),
        "windows_planned": run.counts.get("windows_planned"),
    }


def merged_ranges(spans) -> list[tuple[date, date]]:
    merged: list[list[date]] = []
    for first, last in sorted(spans):
        if merged and first <= merged[-1][1] + timedelta(days=1):
            merged[-1][1] = max(merged[-1][1], last)
        else:
            merged.append([first, last])
    return [(a, b) for a, b in merged]


def retrieval_state(last_success_at: datetime | None, now: datetime) -> str:
    if last_success_at is None:
        return "never"
    age = now - last_success_at
    if age > STALE_AFTER:
        return "stale"
    return "warning" if age > WARNING_AFTER else "fresh"


def automated_proposals_permitted(now: datetime | None = None) -> bool:
    """The gate for any future automated action-ready proposal. Human drafting does not use it."""
    if not AUTOMATED_PROPOSALS_IMPLEMENTED:
        return False
    state = FeedState.objects.filter(source=SOURCE).first()
    return retrieval_state(state.last_success_at if state else None, now or clock()) in ("fresh", "warning")


def screening_status(tenant) -> dict:
    """Completed screening work for one workspace (see the module docstring)."""
    empty = {
        "last_screened_at": None,
        "last_inventory_screening_at": None,
        "last_publication_rescreen_at": None,
        "pending_publications": 0,
        "inventory_screening_pending": False,
        "behind_feed": False,
    }
    if tenant is None:  # Screening is per workspace; the CLI status has none.
        return empty
    from cases.models import WorkspaceRescreen
    from inventory.models import InventoryItem

    current = RecallPublication.objects.filter(
        pk__in=Recall.objects.filter(source=SOURCE).values("current_publication"),
        rescreen_job__isnull=False,
    )
    pending = current.filter(Q(fanout__isnull=True) | Q(fanout__completed_at__isnull=True)).count()
    own_jobs = Job.objects.filter(tenant=tenant, kind=INVENTORY_SCREENING_KIND)
    inventory_at = own_jobs.filter(status=Job.Status.SUCCEEDED).aggregate(at=Max("finished_at"))["at"]
    inventory_pending = own_jobs.filter(status__in=[Job.Status.QUEUED, Job.Status.LEASED]).exists()
    rescreen_at = WorkspaceRescreen.objects.filter(tenant=tenant, completed_at__isnull=False).aggregate(
        at=Max("completed_at")
    )["at"]
    has_stock = InventoryItem.objects.filter(
        tenant=tenant, archived_at__isnull=True, current_revision__isnull=False
    ).exists()
    last = max((t for t in (inventory_at, rescreen_at) if t), default=None)
    return {
        "last_screened_at": _iso(last),
        "last_inventory_screening_at": _iso(inventory_at),
        "last_publication_rescreen_at": _iso(rescreen_at),
        "pending_publications": pending,
        "inventory_screening_pending": inventory_pending,
        "behind_feed": bool(has_stock and (pending or inventory_pending or last is None)),
    }


def feed_status(tenant, *, now: datetime | None = None) -> dict:
    now = now or clock()
    state = FeedState.objects.filter(source=SOURCE).first()
    runs = FeedRun.objects.filter(source=SOURCE)
    succeeded = runs.filter(status=FeedRun.Status.SUCCEEDED)
    last_success_at = state.last_success_at if state else None
    retrieval = retrieval_state(last_success_at, now)

    ranges = merged_ranges(succeeded.values_list("first_day", "last_day"))
    active = (
        Job.objects.filter(kind__in=CPSC_KINDS, status__in=[Job.Status.QUEUED, Job.Status.LEASED])
        .order_by("available_at")
        .first()
    )
    latest_publish = RecallRevision.objects.filter(
        recall__source=SOURCE, pk__in=Recall.objects.filter(source=SOURCE).values("current_revision")
    ).aggregate(latest=Max("last_publish_date"))
    return {
        "source": SOURCE,
        "retrieval": {
            "state": retrieval,
            "last_success_at": _iso(last_success_at),
            "age_seconds": int((now - last_success_at).total_seconds()) if last_success_at else None,
            "warning_after_hours": int(WARNING_AFTER.total_seconds() // 3600),
            "stale_after_hours": int(STALE_AFTER.total_seconds() // 3600),
            "watermark": _iso(state.watermark if state else None),
        },
        "automated_proposals": {
            "implemented": AUTOMATED_PROPOSALS_IMPLEMENTED,
            "permitted": automated_proposals_permitted(now),
            "feed_fresh_enough": retrieval in ("fresh", "warning"),
            "note": (
                "No automated action-ready proposals exist; every proposal is drafted by a human "
                "reviewer. Manual investigation and human workflow stay available when the feed is stale."
            ),
        },
        "last_attempt": run_summary(runs.order_by("-finished_at").first()),
        "last_success": run_summary(state.last_success_run if state else None),
        "last_failure": run_summary(
            runs.filter(status=FeedRun.Status.FAILED).order_by("-finished_at").first()
        ),
        "last_reconciliation": run_summary(
            succeeded.filter(kind=FeedRun.Kind.RECONCILIATION).order_by("-finished_at").first()
        ),
        "active_job": {"id": str(active.id), "kind": active.kind, "status": active.status}
        if active
        else None,
        "coverage": {
            "ranges": [{"first_day": _iso(a), "last_day": _iso(b)} for a, b in ranges],
            "days_covered": sum((b - a).days + 1 for a, b in ranges),
            "history_complete": False,
            "note": (
                "Only the listed LastPublishDate days were fetched completely. Coverage outside them "
                "is unknown; it is not evidence that no notice exists."
            ),
        },
        "latest_upstream_publish_date": _iso(latest_publish["latest"]),
        "screening": screening_status(tenant),
        "checked_at": _iso(now),
    }
