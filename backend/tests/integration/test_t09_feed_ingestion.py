"""T09 feed ingestion on real PostgreSQL, through the real client, adapter, private storage and T06 queue.

Only HTTP is faked: a transport that answers per one-day window. Records are SYNTHETIC variants of
the saved public record, built in memory. Downstream T10 re-screen jobs are asserted as queued and
never run (their handler belongs to T10).
"""

import json
import threading
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jsonschema
import pytest
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone

from common.storage import LocalStorage, StoredObject
from jobs import queue, runner, scheduler
from jobs.models import Job
from recalls import cpsc_client, feed, feed_jobs, feed_status
from recalls.cpsc_staging import plan_reconciliation
from recalls.models import FeedResponse, FeedRun, FeedState, Recall, RecallIdentifier, RecallRevision
from recalls.services import ingest_cpsc_payload
from tests.conftest import signed_in
from tests.openapi_spec import SPEC

pytestmark = pytest.mark.django_db(transaction=True)

PUBLIC = json.loads(
    (Path(settings.REPO_ROOT) / "evaluation/fixtures/public/cpsc-recall-25036.json").read_bytes()
)[0]
D = [date(2024, 11, 5) + timedelta(days=i) for i in range(10)]
JSON = "application/json; charset=utf-8"


def record(recall_id: int, day: date, **changes) -> dict:
    """A SYNTHETIC record: the public one with a new RecallID, number and publish date."""
    base = json.loads(json.dumps(PUBLIC))
    base.update(RecallID=recall_id, RecallNumber=f"S{recall_id}", LastPublishDate=f"{day}T00:00:00")
    base.update(changes)
    return base


def body(records) -> bytes:
    return json.dumps(records, indent=1).encode("utf-8")


class FakeHttp:
    """Answers per day: records (HTTP 200 JSON), raw bytes, or (status, content_type, body). Default `[]`."""

    def __init__(self, by_day=None):
        self.by_day = dict(by_day or {})
        self.calls: list[date] = []
        self.on_call = None

    def __call__(self, url, *, timeout, max_bytes):
        day = date.fromisoformat(parse_qs(urlparse(url).query)["LastPublishDateStart"][0])
        self.calls.append(day)
        if self.on_call:
            self.on_call(day)
        spec = self.by_day.get(day, [])
        if callable(spec):
            spec = spec()
        if isinstance(spec, tuple):
            status, content_type, raw = spec
        else:
            status, content_type, raw = 200, JSON, spec if isinstance(spec, bytes) else body(spec)
        return cpsc_client.RawResponse(status, content_type, raw, url)


@pytest.fixture
def storage(tmp_path, monkeypatch):
    store = LocalStorage(tmp_path / "cpsc-responses")
    monkeypatch.setattr(feed, "get_feed_storage", lambda: store)
    return store


@pytest.fixture
def http(monkeypatch, storage):
    fake = FakeHttp()
    monkeypatch.setattr(feed_jobs, "transport_factory", lambda: fake)
    return fake


def run_feed_jobs(limit=10):
    """Run queued CPSC feed jobs only; downstream kinds stay queued."""
    return runner.run_until_idle("t09-test", kinds=feed_jobs.CPSC_KINDS, limit=limit)


def enqueue_range(kind, first, last):
    plan = plan_reconciliation(first, last)[0]
    return queue.enqueue(
        kind,
        {"first_day": first.isoformat(), "last_day": last.isoformat()},
        dedupe_key=feed_jobs.range_dedupe_key(kind, plan.plan_id),
    )[0]


def enqueue_refresh(today):
    return queue.enqueue(
        feed_jobs.REFRESH_KIND,
        {"today": today.isoformat()},
        dedupe_key=f"test-refresh:{today}:{Job.objects.count()}",
    )[0]


def state():
    return FeedState.objects.get(source="cpsc")


def rescreen_jobs():
    return list(Job.objects.filter(kind=feed.RESCREEN_KIND).order_by("created_at"))


def bootstrap(http, by_day, first=D[0], last=D[2]):
    http.by_day.update(by_day)
    job = enqueue_range(feed_jobs.BOOTSTRAP_KIND, first, last)
    assert run_feed_jobs() == [(job.id, "succeeded")]
    return job


# --- Persistence of a completed batch ----------------------------------------------------------


def test_bootstrap_preserves_exact_bytes_creates_revisions_and_sets_the_watermark(http, storage):
    day1 = body([record(91001, D[0]), record(91002, D[0])])
    http.by_day = {D[0]: day1, D[1]: [record(91003, D[1])]}  # D[2] answers [] (an empty day).

    job = bootstrap(http, {})

    run = FeedRun.objects.get()
    assert (run.kind, run.status, run.first_day, run.last_day) == ("bootstrap", "succeeded", D[0], D[2])
    assert run.job_id == job.id and run.attempt == 1 and run.watermark_after == D[2]
    assert run.counts["revisions_created"] == 3 and run.counts["empty_days"] == 1
    responses = {r.window_start: r for r in FeedResponse.objects.filter(run=run)}
    assert set(responses) == set(D[:3])
    first = responses[D[0]]
    assert first.accepted and first.record_count == 2 and first.http_status == 200
    assert first.request_url == cpsc_client.window_url(D[0], D[0])
    assert first.content_type == JSON and first.adapter_version == "cpsc-adapter-1"
    stored = storage.read(StoredObject(first.storage_key, first.byte_length, first.payload_sha256))
    assert stored == day1  # The exact bytes, not a re-serialization.
    assert responses[D[2]].record_count == 0

    revision = RecallRevision.objects.get(recall__external_id="91001")
    assert revision.hash_scheme == "cpsc-content-v1" and revision.revision == 1
    assert revision.feed_response_id == first.id and revision.payload_sha256 == first.payload_sha256
    assert revision.original_record == record(91001, D[0])
    assert Recall.objects.get(external_id="91001").current_revision_id == revision.id
    assert RecallIdentifier.objects.filter(revision=revision).exists()

    s = state()
    assert s.watermark == D[2] and s.last_success_run_id == run.id and s.last_success_at == run.started_at
    jobs = rescreen_jobs()
    assert len(jobs) == 3 and {j.status for j in jobs} == {"queued"}
    first_job = next(j for j in jobs if j.payload["revision_id"] == str(revision.id))
    publication = Recall.objects.get(external_id="91001").current_publication
    assert (publication.generation, publication.revision_id, publication.rescreen_job_id) == (
        1,
        revision.id,
        first_job.id,
    )
    assert publication.observed_at == first.retrieved_at and publication.feed_response_id == first.id
    assert first_job.payload == {
        "recall_id": str(revision.recall_id),
        "revision_id": str(revision.id),
        "publication_id": str(publication.id),
        "generation": 1,
    }
    assert first_job.dedupe_key == f"recall-rescreen:{publication.id}" and first_job.tenant_id is None
    assert Job.objects.get(pk=job.pk).status == "succeeded"
    assert Job.objects.get(pk=job.pk).result["run_id"] == str(run.id)


def test_identical_rerun_is_a_no_op_and_amendment_creates_a_new_current_revision(http):
    bootstrap(http, {D[0]: [record(91001, D[0])], D[1]: [record(91002, D[1])]})
    assert len(rescreen_jobs()) == 2

    # Incremental from watermark D[2]: windows D[0]..D[3], the same records again (48-hour overlap).
    enqueue_refresh(D[3])
    assert run_feed_jobs()[0][1] == "succeeded"
    rerun = FeedRun.objects.order_by("-finished_at").first()
    assert (rerun.kind, rerun.first_day, rerun.last_day) == ("incremental", D[0], D[3])
    assert rerun.counts["revisions_created"] == 0 and rerun.counts["unchanged"] == 2
    assert RecallRevision.objects.count() == 2 and len(rescreen_jobs()) == 2
    assert state().watermark == D[3]

    # A LastPublishDate-only bump is unchanged; a remedy change is an amendment.
    http.by_day = {
        D[3]: [record(91001, D[3])],
        D[4]: [record(91002, D[4], Remedies=[{"Name": "SYNTHETIC: refund"}])],
    }
    enqueue_refresh(D[4])
    assert run_feed_jobs()[0][1] == "succeeded"
    run = FeedRun.objects.order_by("-finished_at").first()
    assert run.counts["revisions_created"] == 1 and run.counts["unchanged"] == 1
    assert RecallRevision.objects.filter(recall__external_id="91001").count() == 1
    old, new = RecallRevision.objects.filter(recall__external_id="91002").order_by("revision")
    assert (old.revision, new.revision) == (1, 2)
    assert old.original_record == record(91002, D[1])  # The earlier evidence is untouched.
    assert Recall.objects.get(external_id="91002").current_revision_id == new.id
    assert [j.payload["revision_id"] for j in rescreen_jobs()][-1] == str(new.id)
    assert len(rescreen_jobs()) == 3


def test_fixture_era_revision_is_compared_on_the_adapter_hash_without_rewriting_it(http):
    old_record = record(91001, D[0])
    ingest_cpsc_payload(
        json.dumps([old_record]).encode(),
        source_url="https://example.test/synthetic",
        retrieved_at=datetime(2026, 9, 27, tzinfo=UTC),
        payload_label="SYNTHETIC fixture-era load",
    )
    legacy = RecallRevision.objects.get()
    assert legacy.hash_scheme == "record-sha256"
    legacy_hash = legacy.content_hash

    # The same notice republished on a later day: under the old whole-record hash this would differ.
    bootstrap(http, {D[2]: [record(91001, D[2])]})
    assert RecallRevision.objects.count() == 1 and rescreen_jobs() == []
    legacy.refresh_from_db()
    assert (legacy.content_hash, legacy.hash_scheme, legacy.original_record) == (
        legacy_hash,
        "record-sha256",
        old_record,
    )

    http.by_day = {D[3]: [record(91001, D[3], Title="SYNTHETIC amended title")]}
    enqueue_refresh(D[3])
    run_feed_jobs()
    new = RecallRevision.objects.get(revision=2)
    assert new.hash_scheme == "cpsc-content-v1" and RecallRevision.objects.get(revision=1).pk == legacy.pk


# --- Failures never advance freshness ----------------------------------------------------------


def test_partial_failure_stores_bytes_and_metadata_but_no_revisions_or_watermark(http, storage):
    bootstrap(http, {D[0]: [record(91001, D[0])]})
    before = state()
    html = b"<!DOCTYPE html><html><body>Service notice</body></html>"
    http.by_day = {D[3]: [record(91010, D[3])], D[4]: (200, JSON, html)}

    job = enqueue_refresh(D[5])
    assert run_feed_jobs() == [(job.id, "dead")]

    failed = FeedRun.objects.get(status="failed")
    assert (failed.error_code, failed.failed_window, failed.watermark_after) == ("html_body", D[4], None)
    assert failed.counts["windows_fetched"] == 4 and failed.counts["windows_planned"] == 6
    rows = {r.window_start: r for r in failed.responses.all()}
    assert set(rows) == set(D[0:5])  # Nothing was requested after the failure.
    assert rows[D[3]].accepted and not rows[D[4]].accepted and rows[D[4]].error_code == "html_body"
    assert (
        storage.read(StoredObject(rows[D[4]].storage_key, rows[D[4]].byte_length, rows[D[4]].payload_sha256))
        == html
    )
    assert not Recall.objects.filter(external_id="91010").exists()  # Fetched before the failure; not stored.
    after = state()
    assert (after.watermark, after.last_success_at, after.version) == (
        before.watermark,
        before.last_success_at,
        before.version,
    )
    assert Job.objects.get(pk=job.pk).last_error_code == "cpsc_html_body"
    assert http.calls[-1] == D[4]


def test_transient_failure_is_retried_with_backoff_then_succeeds(http):
    bootstrap(http, {D[0]: [record(91001, D[0])]})
    answers = iter([(503, "text/plain", b"")])
    http.by_day[D[3]] = lambda: next(answers, [record(91011, D[3])])

    job = enqueue_refresh(D[3])
    assert run_feed_jobs() == [(job.id, "retry")]
    job.refresh_from_db()
    assert (job.status, job.attempts, job.last_error_code) == ("queued", 1, "TransientFeedError")
    assert FeedRun.objects.get(status="failed").error_code == "http_status"
    assert state().watermark == D[2]

    Job.objects.filter(pk=job.pk).update(available_at=timezone.now())
    assert run_feed_jobs() == [(job.id, "succeeded")]
    run = FeedRun.objects.get(job=job, status="succeeded")
    assert run.attempt == 2 and state().watermark == D[3]
    assert Recall.objects.filter(external_id="91011").exists()


def test_error_inside_the_fenced_commit_rolls_back_every_write(http, monkeypatch):
    bootstrap(http, {D[0]: [record(91001, D[0])]})
    before = (state().watermark, state().version, RecallRevision.objects.count(), FeedRun.objects.count())
    http.by_day = {D[3]: [record(91020, D[3]), record(91021, D[3])]}
    calls = []

    def exploding(original):
        calls.append(original["RecallID"])
        if len(calls) == 2:
            raise RuntimeError("SYNTHETIC failure after the first revision was written")
        return []

    monkeypatch.setattr(feed, "extract_identifiers", exploding)
    job = enqueue_refresh(D[3])
    assert run_feed_jobs() == [(job.id, "retry")]
    assert len(calls) == 2
    after = (state().watermark, state().version, RecallRevision.objects.count(), FeedRun.objects.count())
    assert after == before
    assert not Recall.objects.filter(external_id__in=["91020", "91021"]).exists()
    assert Job.objects.filter(kind=feed.RESCREEN_KIND).count() == 1  # Only the bootstrap's.


# --- Concurrency and retried completion --------------------------------------------------------


def test_a_worker_whose_lease_was_taken_over_commits_nothing(http):
    bootstrap(http, {D[0]: [record(91001, D[0])]})
    http.by_day = {D[3]: [record(91030, D[3])]}
    job = enqueue_refresh(D[3])
    stale = queue.claim("worker-a", kinds=feed_jobs.CPSC_KINDS)
    Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    fresh = queue.claim("worker-b", kinds=feed_jobs.CPSC_KINDS)
    assert fresh.job_id == job.id and fresh.attempt == 2

    assert runner.run_lease(stale) == "stale"
    assert not Recall.objects.filter(external_id="91030").exists()
    assert FeedRun.objects.filter(job=job).count() == 0

    assert runner.run_lease(fresh) == "succeeded"
    assert FeedRun.objects.filter(job=job, status="succeeded").count() == 1
    assert RecallRevision.objects.filter(recall__external_id="91030").count() == 1
    assert Job.objects.filter(kind=feed.RESCREEN_KIND).count() == 2


def test_concurrent_overlapping_completions_store_each_revision_once(http):
    bootstrap(http, {D[0]: [record(91001, D[0])]})
    http.by_day = {D[3]: [record(91040, D[3]), record(91041, D[3])]}
    first, second = enqueue_refresh(D[3]), enqueue_refresh(D[4])
    leases = [queue.claim(f"worker-{i}", kinds=feed_jobs.CPSC_KINDS) for i in range(2)]
    assert {lease.job_id for lease in leases} == {first.id, second.id}
    barrier = threading.Barrier(2)
    http.on_call = lambda day: barrier.wait(timeout=10) if day == D[3] else None
    outcomes = [None, None]

    def work(index):
        try:
            outcomes[index] = runner.run_lease(leases[index])
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert outcomes == ["succeeded", "succeeded"]
    assert RecallRevision.objects.filter(recall__external_id__in=["91040", "91041"]).count() == 2
    runs = FeedRun.objects.filter(job__in=[first, second])
    assert sorted(r.counts["revisions_created"] for r in runs) == [0, 2]
    assert state().watermark == D[4]
    assert Job.objects.filter(kind=feed.RESCREEN_KIND).count() == 3


def test_a_slower_older_retrieval_keeps_evidence_but_does_not_become_current(http, storage):
    earlier = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
    later = earlier + timedelta(hours=1)
    fake_old = FakeHttp({D[0]: [record(91050, D[0])]})
    fake_new = FakeHttp({D[0]: [record(91050, D[0], Title="SYNTHETIC newer title")]})
    plan = plan_reconciliation(D[0], D[0])[0]
    old = feed.fetch_plan(
        plan, FeedRun.Kind.RECONCILIATION, transport=fake_old, storage=storage, now=lambda: earlier
    )
    new = feed.fetch_plan(
        plan, FeedRun.Kind.RECONCILIATION, transport=fake_new, storage=storage, now=lambda: later
    )
    with transaction.atomic():
        feed.persist_completed(new)
    with transaction.atomic():
        result = feed.persist_completed(old)

    assert result["not_current"] == 1 and result["revisions_created"] == 1 and result["rescreen_jobs"] == 0
    recall = Recall.objects.get(external_id="91050")
    assert recall.current_revision.title == "SYNTHETIC newer title"
    assert recall.revisions.count() == 2
    with pytest.raises(RuntimeError):
        feed.persist_completed(new)  # Outside a transaction it refuses to run at all.


# --- Watermark, coverage, commands and schedule ------------------------------------------------


def test_reconciliation_records_coverage_without_moving_watermark_or_freshness(http):
    bootstrap(http, {D[6]: [record(91001, D[6])]}, first=D[5], last=D[7])
    before = state()
    enqueue_range(feed_jobs.RECONCILE_KIND, D[0], D[2])
    run_feed_jobs()
    after = state()
    assert (after.watermark, after.last_success_at, after.last_success_run_id) == (
        before.watermark,
        before.last_success_at,
        before.last_success_run_id,
    )
    status = feed_status.feed_status(None)
    assert status["coverage"]["ranges"] == [
        {"first_day": "2024-11-05", "last_day": "2024-11-07"},
        {"first_day": "2024-11-10", "last_day": "2024-11-12"},
    ]
    assert status["coverage"]["history_complete"] is False
    assert status["last_reconciliation"]["first_day"] == "2024-11-05"


def test_refresh_without_watermark_is_refused_without_fetching(http):
    job = enqueue_refresh(D[3])
    assert run_feed_jobs() == [(job.id, "dead")]
    assert Job.objects.get(pk=job.pk).last_error_code == "no_watermark"
    assert http.calls == [] and FeedRun.objects.count() == 0


def test_commands_are_bounded_and_deduplicated(http):
    out = StringIO()
    with pytest.raises(CommandError, match="No watermark"):
        call_command("ingest_cpsc", "--once")
    with pytest.raises(CommandError, match="exceed the limit of 1"):
        call_command("ingest_cpsc", "--bootstrap", "2024-01-01", "2024-03-01")
    with pytest.raises(CommandError, match="exceed the limit of 3"):
        call_command("ingest_cpsc", "--reconcile", "2024-01-01", "2024-06-30")
    with pytest.raises(CommandError, match="in the future"):
        call_command(
            "ingest_cpsc",
            "--reconcile",
            "2024-01-01",
            (timezone.now().date() + timedelta(days=2)).isoformat(),
        )
    assert Job.objects.count() == 0 and http.calls == []

    call_command("ingest_cpsc", "--reconcile", "2024-01-01", "2024-03-01", stdout=out)
    rows = json.loads(out.getvalue())
    assert [r["created"] for r in rows] == [True, True]
    assert {r["status"] for r in rows} == {"queued"} and http.calls == []  # Nothing fetched without --run.
    out = StringIO()
    call_command("ingest_cpsc", "--reconcile", "2024-01-01", "2024-03-01", stdout=out)
    assert [r["created"] for r in json.loads(out.getvalue())] == [False, False]

    Job.objects.all().delete()
    http.by_day = {D[0]: [record(91001, D[0])]}
    out = StringIO()
    call_command("ingest_cpsc", "--bootstrap", D[0].isoformat(), D[2].isoformat(), "--run", stdout=out)
    (row,) = json.loads(out.getvalue())
    assert (row["status"], row["ran"], row["result"]["watermark"]) == ("succeeded", "succeeded", "2024-11-07")
    out = StringIO()
    call_command("ingest_cpsc", "--once", "--today", D[3].isoformat(), "--run", stdout=out)
    assert json.loads(out.getvalue())[0]["status"] == "succeeded"
    assert Job.objects.get(kind=feed.RESCREEN_KIND).status == "queued"  # Never drained by --run.
    out = StringIO()
    call_command("ingest_cpsc", "--status", stdout=out)
    assert json.loads(out.getvalue())["retrieval"]["watermark"] == "2024-11-08"


def test_six_hour_schedule_is_opt_in(http, settings):
    now = datetime(2026, 10, 25, 7, 30, tzinfo=UTC)
    settings.CPSC_SCHEDULE_ENABLED = False
    assert [row["schedule"] for row in scheduler.tick(now)] == ["maintenance"]
    assert not Job.objects.filter(kind=feed_jobs.REFRESH_KIND).exists()

    settings.CPSC_SCHEDULE_ENABLED = True
    rows = scheduler.tick(now)
    scheduler.tick(now + timedelta(hours=2))  # The same 06:00 slot: no second job.
    job = Job.objects.get(kind=feed_jobs.REFRESH_KIND)
    assert job.payload == {"slot": "2026-10-25T06:00:00+00:00"} and job.schedule_name == "cpsc-refresh"
    assert any(row["schedule"] == "cpsc-refresh" and row["created"] for row in rows)
    scheduler.tick(now + timedelta(hours=6))
    assert Job.objects.filter(kind=feed_jobs.REFRESH_KIND).count() == 2


# --- Status endpoint and stale detection -------------------------------------------------------


def test_feed_status_endpoint_keeps_retrieval_coverage_and_screening_separate(
    http, api_client, operator_a, monkeypatch
):
    user, membership = operator_a
    signed_in(api_client, user, membership.tenant)
    status_schema = SPEC["paths"]["/feed-status"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]

    never = api_client.get("/api/v1/feed-status")
    assert never.status_code == 200
    jsonschema.validate(never.json(), status_schema)
    assert never.json()["retrieval"]["state"] == "never"
    assert never.json()["automated_proposals"]["implemented"] is False
    assert never.json()["automated_proposals"]["permitted"] is False
    assert never.json()["coverage"]["ranges"] == []

    bootstrap(http, {D[0]: [record(91001, D[0])]})
    success_at = state().last_success_at
    fresh = api_client.get("/api/v1/feed-status").json()
    jsonschema.validate(fresh, status_schema)
    assert fresh["retrieval"]["state"] == "fresh" and fresh["retrieval"]["watermark"] == "2024-11-07"
    assert fresh["coverage"]["days_covered"] == 3 and fresh["coverage"]["history_complete"] is False
    assert fresh["latest_upstream_publish_date"] == "2024-11-05"
    # The re-screen fan-out is queued, not run: one current publication is still pending. This
    # workspace has no stock, so nothing of its own is behind.
    assert fresh["screening"]["pending_publications"] == 1
    assert fresh["screening"]["last_screened_at"] is None and fresh["screening"]["behind_feed"] is False
    assert fresh["automated_proposals"] == {**never.json()["automated_proposals"], "feed_fresh_enough": True}

    # A later failure is shown as the last attempt but changes neither freshness nor coverage.
    http.by_day[D[3]] = (200, "text/html", b"<html></html>")
    enqueue_refresh(D[3])
    run_feed_jobs()
    after_failure = api_client.get("/api/v1/feed-status").json()
    assert after_failure["last_attempt"]["status"] == "failed"
    assert after_failure["last_failure"]["error_code"] == "not_json_content_type"
    assert after_failure["last_success"]["status"] == "succeeded"
    assert after_failure["retrieval"]["last_success_at"] == fresh["retrieval"]["last_success_at"]
    assert after_failure["coverage"] == fresh["coverage"]

    for hours, expected in ((11, "warning"), (13, "stale")):
        monkeypatch.setattr(feed_status, "clock", lambda h=hours: success_at + timedelta(hours=h))
        aged = api_client.get("/api/v1/feed-status").json()
        assert aged["retrieval"]["state"] == expected
        assert aged["automated_proposals"]["feed_fresh_enough"] is (expected == "warning")
        assert aged["automated_proposals"]["permitted"] is False  # No automation exists to permit.
    monkeypatch.setattr(feed_status, "clock", timezone.now)

    # Screening age is the workspace's own: a succeeded screening job after the newest revision.
    screened = queue.enqueue("cases.screen_inventory", {}, tenant=membership.tenant, actor=user)[0]
    Job.objects.filter(pk=screened.pk).update(status="succeeded", finished_at=timezone.now())
    screening = api_client.get("/api/v1/feed-status").json()["screening"]
    assert screening["last_inventory_screening_at"] is not None
    assert screening["last_screened_at"] == screening["last_inventory_screening_at"]
    assert screening["last_publication_rescreen_at"] is None and screening["pending_publications"] == 1


def test_feed_status_requires_a_signed_in_member(api_client):
    response = api_client.get("/api/v1/feed-status")
    assert response.status_code in (401, 403)
    assert "error" in response.json()


def test_feed_revert_is_a_new_publication_and_stale_responses_use_the_latest_observation(storage):
    t = [datetime(2026, 10, 25, h, 0, tzinfo=UTC) for h in range(1, 8)]
    a, b = record(91060, D[0]), record(91060, D[0], Remedies=[{"Name": "SYNTHETIC: B remedy"}])
    plan = plan_reconciliation(D[0], D[0])[0]

    def ingest(content, at):
        fetched = feed.fetch_plan(
            plan,
            FeedRun.Kind.RECONCILIATION,
            transport=FakeHttp({D[0]: [content]}),
            storage=storage,
            now=lambda: at,
        )
        with transaction.atomic():
            return feed.persist_completed(fetched)

    assert ingest(a, t[0])["publications_created"] == 1
    assert ingest(b, t[1])["publications_created"] == 1
    reverted = ingest(a, t[3])  # A -> B -> A: no new revision, a new publication.
    assert (reverted["revisions_created"], reverted["publications_created"], reverted["reverted"]) == (
        0,
        1,
        1,
    )
    recall = Recall.objects.get(external_id="91060")
    publications = list(recall.publications.order_by("generation"))
    assert [p.generation for p in publications] == [1, 2, 3]
    assert publications[0].revision_id == publications[2].revision_id != publications[1].revision_id
    assert publications[2].previous_revision_id == publications[1].revision_id
    assert publications[2].observed_at == t[3] and recall.current_publication_id == publications[2].id
    keys = sorted(Job.objects.filter(kind=feed.RESCREEN_KIND).values_list("dedupe_key", flat=True))
    assert keys == sorted(f"recall-rescreen:{p.id}" for p in publications)

    # B fetched at t3 is older than A's latest observation (t4), although A's revision was first
    # retrieved at t1: the old revision-timestamp comparison would have wrongly accepted it.
    assert ingest(b, t[2])["not_current"] == 1
    # An identical repeat moves only the observation time; then B fetched before it is refused.
    repeat = ingest(a, t[5])
    assert (repeat["unchanged"], repeat["publications_created"], repeat["rescreen_jobs"]) == (1, 0, 0)
    recall.refresh_from_db()
    assert recall.current_observed_at == t[5] and recall.current_publication_id == publications[2].id
    assert ingest(b, t[4])["not_current"] == 1
    assert ingest(b, t[6])["publications_created"] == 1  # Genuinely newer B: generation 4.
    recall.refresh_from_db()
    assert (
        recall.current_publication.generation == 4
        and Job.objects.filter(kind=feed.RESCREEN_KIND).count() == 4
    )
