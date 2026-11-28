"""Deterministic window planning and staged batches for CPSC ingestion (T09 checkpoint 3).

Database-free. A plan is a list of **one-day** `LastPublishDate` windows, because one-day windows
are the only date behavior observed in fixture checks. Multi-day windows and
any result cap are untested, so they are not used.

- `plan_incremental`: from the completed watermark minus a 48-hour overlap (§7.7 step 3) through
  `today`. No watermark, or a gap longer than `MAX_INCREMENTAL_DAYS`, is refused: that needs a
  reconciliation first.
- `plan_reconciliation`: the whole of an explicit history range, contiguous and gap-free, split
  into batches. Its progress is a reconciliation cursor, separate from the incremental watermark.
- `stage_batch`: runs each window through `cpsc_client.fetch_publish_window`, keeps every
  response's provenance (empty days included), deduplicates overlap by RecallID and content
  hash, and classifies notices as new, unchanged or amended against injected known revisions.
  Any fetch failure, an oversized single day (which cannot be split further) or one RecallID with
  two different contents fails the whole batch. A failed batch has **no** watermark.

The caller (a later database checkpoint, inside a T06 job) must store a completed batch's
responses and new revisions and advance its watermark in **one transaction**, and only when
`batch.completed` is true. Nothing here persists, schedules or claims freshness.
"""

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from recalls import cpsc_client
from recalls.cpsc_adapter import CpscNotice, CpscResponseError, changed_fields, classify

PLAN_VERSION = "cpsc-plan-1"
OVERLAP_DAYS = 2  # 48 hours of one-day windows before the watermark.
MAX_INCREMENTAL_DAYS = 31
RECONCILIATION_BATCH_DAYS = 31
INCREMENTAL = "incremental"
RECONCILIATION = "reconciliation"


class PlanError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class WindowPlan:
    kind: str  # INCREMENTAL or RECONCILIATION
    days: tuple[date, ...]  # Contiguous one-day windows, ascending.
    watermark_on_success: date  # Incremental watermark, or reconciliation cursor, if all succeed.
    previous_watermark: date | None = None
    sequence: int = 1  # Reconciliation batch number, 1-based.
    of: int = 1

    @property
    def plan_id(self) -> str:
        """Stable identity: the same inputs give the same plan and ID (idempotency key material)."""
        text = f"{PLAN_VERSION}|{self.kind}|{self.days[0]}|{self.days[-1]}|{self.watermark_on_success}"
        return hashlib.sha256(text.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class KnownRevision:
    """What storage already holds for a RecallID: its latest content hash and, if available, record."""

    content_hash: str
    original: dict | None = None


@dataclass(frozen=True)
class StagedNotice:
    notice: CpscNotice
    status: str  # "new", "unchanged" or "amended"
    window: date  # The one-day window whose response supplied the kept copy.
    changed_fields: tuple[str, ...] = ()
    also_seen_in: tuple[date, ...] = ()  # Overlapping windows that returned the same content.


@dataclass(frozen=True)
class StagedBatch:
    plan: WindowPlan
    responses: tuple[cpsc_client.WindowResult, ...]  # One per fetched window, in order, with provenance.
    notices: tuple[StagedNotice, ...]
    error_code: str | None = None
    error: str | None = None
    failed_window: date | None = None
    empty_days: tuple[date, ...] = ()
    overlap_duplicates: int = 0

    @property
    def completed(self) -> bool:
        return self.error_code is None and len(self.responses) == len(self.plan.days)

    @property
    def completed_watermark(self) -> date | None:
        """The value to store with this batch, or None. Never set for a failed or partial batch."""
        return self.plan.watermark_on_success if self.completed else None

    def counts(self) -> dict:
        statuses = [n.status for n in self.notices]
        return {
            "windows_planned": len(self.plan.days),
            "windows_fetched": len(self.responses),
            "empty_days": len(self.empty_days),
            "notices": len(self.notices),
            "new": statuses.count("new"),
            "unchanged": statuses.count("unchanged"),
            "amended": statuses.count("amended"),
            "overlap_duplicates": self.overlap_duplicates,
        }


# --- Plans -------------------------------------------------------------------------------------


def _days(first: date, last: date) -> tuple[date, ...]:
    return tuple(first + timedelta(days=offset) for offset in range((last - first).days + 1))


def plan_incremental(
    previous_watermark: date | None,
    today: date,
    *,
    overlap_days: int = OVERLAP_DAYS,
    max_days: int = MAX_INCREMENTAL_DAYS,
) -> WindowPlan:
    """One-day windows from (watermark - overlap) through today, inclusive."""
    if previous_watermark is None:
        raise PlanError("no_watermark", "no completed watermark: run a reconciliation first")
    if previous_watermark > today:
        raise PlanError("watermark_in_future", f"watermark {previous_watermark} is after {today}")
    first = previous_watermark - timedelta(days=overlap_days)
    days = _days(first, today)
    if len(days) > max_days:
        raise PlanError(
            "gap_too_large",
            f"{len(days)} days since {first} exceed {max_days}: run a reconciliation for the gap",
        )
    return WindowPlan(INCREMENTAL, days, watermark_on_success=today, previous_watermark=previous_watermark)


def plan_reconciliation(
    first_day: date, last_day: date, *, batch_days: int = RECONCILIATION_BATCH_DAYS
) -> tuple[WindowPlan, ...]:
    """Every day of [first_day, last_day] exactly once, in batches; each batch's cursor is its last day."""
    if first_day > last_day:
        raise PlanError("range_invalid", f"{first_day} is after {last_day}")
    if batch_days < 1:
        raise PlanError("range_invalid", "batch_days must be at least 1")
    days = _days(first_day, last_day)
    chunks = [days[i : i + batch_days] for i in range(0, len(days), batch_days)]
    return tuple(
        WindowPlan(RECONCILIATION, chunk, watermark_on_success=chunk[-1], sequence=i, of=len(chunks))
        for i, chunk in enumerate(chunks, start=1)
    )


# --- Staging -----------------------------------------------------------------------------------

Fetch = Callable[[date, date], cpsc_client.WindowResult]


def stage_batch(
    plan: WindowPlan,
    *,
    fetch: Fetch = cpsc_client.fetch_publish_window,
    known: Mapping[str, KnownRevision] | Callable[[str], KnownRevision | None] | None = None,
) -> StagedBatch:
    """Fetch every window of the plan in order and stage the result. Stops at the first failure."""
    lookup = _lookup(known)
    responses: list[cpsc_client.WindowResult] = []
    kept: dict[str, StagedNotice] = {}
    empty: list[date] = []
    duplicates = 0

    def failed(code, message, day):
        # Keep what was fetched for diagnostics; it carries no watermark and must not be stored as complete.
        return StagedBatch(
            plan, tuple(responses), tuple(kept.values()), code, message, day, tuple(empty), duplicates
        )

    for day in plan.days:
        try:
            result = fetch(day, day)
        except CpscResponseError as exc:
            message = str(exc)
            if exc.code in {"too_large", "too_many_records"}:
                message += (
                    "; a one-day window cannot be split further: a supported retrieval method is needed"
                )
            return failed(exc.code, message, day)
        if (result.start, result.end) != (day, day):
            return failed("window_mismatch", f"fetch returned {result.start}..{result.end} for {day}", day)
        responses.append(result)
        if not result.response.notices:
            empty.append(day)
        for notice in result.response.notices:
            earlier = kept.get(notice.source_id)
            if earlier is None:
                kept[notice.source_id] = _classify(notice, day, lookup(notice.source_id))
                continue
            if earlier.notice.content_hash != notice.content_hash:
                return failed(
                    "conflicting_record",
                    f"RecallID {notice.source_id} differs between windows {earlier.window} and {day}",
                    day,
                )
            duplicates += 1
            kept[notice.source_id] = StagedNotice(
                earlier.notice,
                earlier.status,
                earlier.window,
                earlier.changed_fields,
                earlier.also_seen_in + (day,),
            )
    return StagedBatch(
        plan, tuple(responses), tuple(kept.values()), empty_days=tuple(empty), overlap_duplicates=duplicates
    )


def _lookup(known):
    if known is None:
        return lambda source_id: None
    if callable(known):
        return known
    return known.get


def _classify(notice: CpscNotice, day: date, previous: KnownRevision | None) -> StagedNotice:
    status = classify(previous.content_hash if previous else None, notice)
    fields = ()
    if status == "amended" and previous is not None and previous.original is not None:
        fields = tuple(changed_fields(previous.original, notice))
    return StagedNotice(notice, status, day, fields)
