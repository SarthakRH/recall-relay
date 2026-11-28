"""CPSC feed ingestion: staged one-day windows -> private raw bytes -> immutable revisions (T09).

Order of work for one plan (master guide §7.7 steps 3, 5, 6):
1. Fetch every window through `cpsc_client` with a recording transport, outside any transaction.
   The job's lease is checked before each request.
2. Write the exact bytes of every HTTP response to private storage (object writes are not
   transactional; an object left by a later rollback is unreferenced, never treated as evidence).
3. Failed or partial plan: record a failed `FeedRun` with its responses and error in its own
   transaction. Nothing else changes: no revision, no watermark, no freshness.
4. Completed plan: inside the caller's fenced transaction (`with ctx.commit()`), lock the feed
   state, store the run, its responses and new revisions, and advance the watermark (never
   backwards). Each change of current content is a new publication (`recalls.publication`), which
   enqueues T10's re-screen job, keyed by publication, in the same transaction.

Revision comparison is always on the adapter content hash. A fixture-era revision
(`record-sha256`) is compared by recomputing the adapter hash from its stored `original_record`;
the stored row is not changed.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from django.conf import settings
from django.db import transaction

from common.storage import LocalStorage, StoredObject
from recalls import cpsc_client, publication
from recalls.cpsc_adapter import ADAPTER_VERSION, CpscNotice, content_hash
from recalls.cpsc_staging import (
    PLAN_VERSION,
    KnownRevision,
    StagedBatch,
    WindowPlan,
    stage_batch,
)
from recalls.extraction import EXTRACTOR_VERSION, extract_identifiers
from recalls.models import FeedResponse, FeedRun, FeedState, Recall, RecallIdentifier, RecallRevision
from recalls.publication import observe_current, publish

SOURCE = Recall.Source.CPSC
RESCREEN_KIND = publication.RESCREEN_KIND
# Transport-level failures that may clear on their own; anything else is a data problem.
TRANSIENT_CODES = frozenset({"timeout", "network", "http_status"})


def get_feed_storage():
    """Private local-development store for raw feed responses (same pattern as photo storage)."""
    return LocalStorage(settings.REPO_ROOT / ".local-storage" / "cpsc-responses")


# --- Recording transport ---------------------------------------------------------------------


@dataclass
class Recorded:
    url: str
    raw: cpsc_client.RawResponse
    received_at: datetime
    stored: StoredObject | None = None


@dataclass
class RecordingTransport:
    """Wraps a transport and keeps every HTTP answer it returns, so the bytes can be preserved."""

    inner: Callable
    before_request: Callable[[], None] = lambda: None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    answers: dict[str, Recorded] = field(default_factory=dict)

    def __call__(self, url, *, timeout, max_bytes):
        self.before_request()
        raw = self.inner(url, timeout=timeout, max_bytes=max_bytes)
        self.answers[url] = Recorded(url, raw, self.clock())
        return raw


def ensure_state() -> FeedState:
    """The source's state row. INSERT ... ON CONFLICT DO NOTHING, so concurrent first runs never abort."""
    FeedState.objects.bulk_create([FeedState(source=SOURCE)], ignore_conflicts=True)
    return FeedState.objects.get(source=SOURCE)


def locked_state() -> FeedState:
    """Lock the state row; concurrent completions serialize here."""
    ensure_state()
    return FeedState.objects.select_for_update().get(source=SOURCE)


# --- Known revisions -------------------------------------------------------------------------


def adapter_hash(revision: RecallRevision) -> str:
    """The adapter content hash of a stored revision, under either hash scheme."""
    if revision.hash_scheme == RecallRevision.HashScheme.CPSC_CONTENT_V1:
        return revision.content_hash
    return content_hash(revision.original_record)


def known_revision(source_id: str) -> KnownRevision | None:
    """Staging preview only; `_store_notice` re-checks under the row lock before writing."""
    recall = (
        Recall.objects.filter(source=SOURCE, external_id=source_id).select_related("current_revision").first()
    )
    current = recall.current_revision if recall else None
    return KnownRevision(adapter_hash(current), current.original_record) if current else None


# --- Running a plan --------------------------------------------------------------------------


@dataclass(frozen=True)
class FetchedPlan:
    plan: WindowPlan
    kind: str
    batch: StagedBatch
    answers: dict[str, Recorded]
    started_at: datetime


def fetch_plan(
    plan: WindowPlan, kind: str, *, transport=None, before_request=lambda: None, storage=None, now=None
) -> FetchedPlan:
    """Steps 1-2: fetch and stage every window, then preserve every response's bytes privately."""
    clock = now or (lambda: datetime.now(UTC))
    started_at = clock()
    recorder = RecordingTransport(
        transport or cpsc_client.UrllibTransport(), before_request=before_request, clock=clock
    )

    def fetch(start, end):
        return cpsc_client.fetch_publish_window(start, end, transport=recorder, now=clock)

    batch = stage_batch(plan, fetch=fetch, known=known_revision)
    storage = storage or get_feed_storage()
    for answer in recorder.answers.values():
        answer.stored = storage.write(answer.raw.body)
    return FetchedPlan(plan, kind, batch, dict(recorder.answers), started_at)


def _response_rows(run: FeedRun, fetched: FetchedPlan) -> dict[date, FeedResponse]:
    accepted = {r.start: r for r in fetched.batch.responses}
    rows = {}
    for day in fetched.plan.days:
        answer = fetched.answers.get(cpsc_client.window_url(day, day))
        if answer is None:  # Not requested (after a failure) or no HTTP answer (timeout, network).
            continue
        window = accepted.get(day)
        provenance = window.response.provenance if window else None
        rows[day] = FeedResponse.objects.create(
            run=run,
            window_start=day,
            window_end=day,
            request_url=answer.url,
            http_status=answer.raw.status,
            content_type=answer.raw.content_type[:200],
            retrieved_at=provenance.retrieved_at if provenance else answer.received_at,
            byte_length=answer.stored.size,
            payload_sha256=answer.stored.sha256,
            storage_key=answer.stored.key,
            storage_version_id=answer.stored.version_id or "",
            adapter_version=ADAPTER_VERSION,
            accepted=window is not None,
            record_count=len(window.response.notices) if window else None,
            error_code="" if window else (fetched.batch.error_code or ""),
        )
    return rows


def _run_fields(fetched: FetchedPlan, job=None, attempt=0) -> dict:
    plan = fetched.plan
    return {
        "source": SOURCE,
        "kind": fetched.kind,
        "plan_id": plan.plan_id,
        "plan_version": PLAN_VERSION,
        "first_day": plan.days[0],
        "last_day": plan.days[-1],
        "previous_watermark": plan.previous_watermark,
        "job": job,
        "attempt": attempt,
        "started_at": fetched.started_at,
    }


def record_failed_run(fetched: FetchedPlan, *, job=None, attempt=0) -> FeedRun:
    """Step 3: failure metadata and the bytes already fetched. Advances nothing."""
    batch = fetched.batch
    with transaction.atomic():
        run = FeedRun.objects.create(
            **_run_fields(fetched, job, attempt),
            status=FeedRun.Status.FAILED,
            counts=batch.counts(),
            error_code=(batch.error_code or "unknown")[:60],
            error_message=(batch.error or "")[:2000],
            failed_window=batch.failed_window,
        )
        _response_rows(run, fetched)
    return run


def persist_completed(fetched: FetchedPlan, *, job=None, attempt=0) -> dict:
    """Step 4. Call inside the fenced transaction (`with ctx.commit()`); raises if not atomic."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("persist_completed must run inside the fenced job transaction")
    batch = fetched.batch
    if not batch.completed:
        raise ValueError("only a completed batch can be persisted")
    state = locked_state()

    advances = fetched.kind in (FeedRun.Kind.INCREMENTAL, FeedRun.Kind.BOOTSTRAP)
    watermark = state.watermark
    if advances and (watermark is None or batch.completed_watermark > watermark):
        watermark = batch.completed_watermark
    run = FeedRun.objects.create(
        **_run_fields(fetched, job, attempt), status=FeedRun.Status.SUCCEEDED, watermark_after=watermark
    )
    totals = dict.fromkeys(_OUTCOMES, 0)
    rows = _response_rows(run, fetched)
    for staged in batch.notices:
        outcome = _store_notice(staged.notice, rows[staged.window])
        for key, value in outcome.items():
            totals[key] += value

    run.counts = {**batch.counts(), **totals}
    run.save(update_fields=["counts"])
    # Freshness is the start of the verified retrieval, conservatively, and it never moves backwards.
    if advances:
        state.watermark = watermark
        if state.last_success_at is None or fetched.started_at >= state.last_success_at:
            state.last_success_at = fetched.started_at
            state.last_success_run = run
    state.version += 1
    state.save()
    return {"run_id": str(run.id), "kind": fetched.kind, "watermark": _iso(watermark), **run.counts}


_OUTCOMES = (
    "revisions_created",
    "became_current",
    "unchanged",
    "not_current",
    "identifiers_created",
    "publications_created",
    "reverted",
    "rescreen_jobs",
)


def _iso(value):
    return value.isoformat() if value else None


def _store_notice(notice: CpscNotice, response: FeedResponse) -> dict:
    """Store a new or amended revision; an identical one is a no-op. Re-checked under the row lock."""
    out = dict.fromkeys(_OUTCOMES, 0)
    recall, _ = Recall.objects.get_or_create(
        source=SOURCE, external_id=notice.source_id, defaults={"recall_number": notice.recall_number}
    )
    recall = (
        Recall.objects.select_for_update(of=("self",)).select_related("current_revision").get(pk=recall.pk)
    )
    current = recall.current_revision
    match = next(
        (r for r in recall.revisions.order_by("-revision") if adapter_hash(r) == notice.content_hash), None
    )
    if match is not None and current is not None and match.pk == current.pk:
        out["unchanged"] = 1  # Identical repeat: no revision, no publication, no re-screen.
        if observe_current(recall, response.retrieved_at):
            recall.save(update_fields=["current_observed_at", "updated_at"])
        return out

    if match is None:
        latest = recall.revisions.order_by("-revision").first()
        match = RecallRevision.objects.create(
            recall=recall,
            revision=(latest.revision + 1) if latest else 1,
            content_hash=notice.content_hash,
            hash_scheme=RecallRevision.HashScheme.CPSC_CONTENT_V1,
            feed_response=response,
            original_record=notice.original,
            payload_sha256=response.payload_sha256,
            payload_label=f"CPSC feed window {response.window_start.isoformat()}",
            source_url=response.request_url,
            retrieved_at=response.retrieved_at,
            recall_date=notice.recall_date,
            last_publish_date=notice.last_publish_date,
            title=notice.title,
            description=notice.description,
            notice_url=notice.notice_url,
            extractor_version=EXTRACTOR_VERSION,
        )
        identifiers = extract_identifiers(notice.original)
        RecallIdentifier.objects.bulk_create(
            [
                RecallIdentifier(revision=match, extractor_version=EXTRACTOR_VERSION, **vars(identifier))
                for identifier in identifiers
            ]
        )
        out["revisions_created"] = 1
        out["identifiers_created"] = len(identifiers)

    # Only a response retrieved no earlier than the latest observation of the current content may
    # change it: a slower run that fetched earlier must not roll the notice back. This compares with
    # the latest publication observation, never a reused revision's original retrieval time. Its
    # revision is still kept as evidence.
    latest_seen = recall.current_observed_at or (current.retrieved_at if current else None)
    if latest_seen is not None and response.retrieved_at < latest_seen:
        out["not_current"] = 1
        return out
    published = publish(recall, match, observed_at=response.retrieved_at, feed_response=response)
    recall.recall_number = notice.recall_number
    recall.save(
        update_fields=[
            "current_revision",
            "current_publication",
            "current_observed_at",
            "recall_number",
            "updated_at",
        ]
    )
    out["became_current"] = 1
    out["publications_created"] = 1
    out["reverted"] = int(out["revisions_created"] == 0)  # Earlier content is current again.
    out["rescreen_jobs"] = int(published.rescreen_job_id is not None)
    return out
