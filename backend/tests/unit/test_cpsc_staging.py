"""T09 window planning and staged batches, with injected fake HTTP responses (no network, no database).

Each fake response goes through the real `cpsc_client` and `cpsc_adapter`. Records are SYNTHETIC
variants of the saved public record, built in memory.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.conf import settings

from recalls import cpsc_client as client
from recalls import cpsc_staging as staging
from recalls.cpsc_adapter import content_hash

PUBLIC = json.loads(
    (Path(settings.REPO_ROOT) / "evaluation/fixtures/public/cpsc-recall-25036.json").read_bytes()
)[0]
NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
D = [date(2024, 11, 5) + timedelta(days=i) for i in range(6)]  # 2024-11-05 .. 2024-11-10


def record(recall_id: int, day: date, **changes) -> dict:
    """A SYNTHETIC record: the public one with a new RecallID, number and publish date."""
    base = json.loads(json.dumps(PUBLIC))
    base.update(RecallID=recall_id, RecallNumber=f"S{recall_id}", LastPublishDate=f"{day}T00:00:00")
    base.update(changes)
    return base


def minimal_record(recall_id: int, day: date) -> dict:
    """A small SYNTHETIC record with only the essential fields (for record-count limits)."""
    return {
        "RecallID": recall_id,
        "RecallNumber": f"S{recall_id}",
        "Title": "Synthetic notice",
        "Description": "Synthetic description",
        "LastPublishDate": f"{day}T00:00:00",
    }


def fake_fetch(by_day: dict):
    """A fetch function backed by fake HTTP answers: a list of records (HTTP 200 JSON), raw bytes,
    or a (status, content_type, body) tuple. Days not listed answer `[]`."""
    calls = []

    def transport_for(spec):
        if isinstance(spec, tuple):
            status, content_type, body = spec
        else:
            status, content_type = 200, "application/json; charset=utf-8"
            body = spec if isinstance(spec, bytes) else json.dumps(spec).encode("utf-8")
        return lambda url, *, timeout, max_bytes: client.RawResponse(status, content_type, body, url)

    def fetch(start, end):
        calls.append(start)
        transport = transport_for(by_day.get(start, []))
        return client.fetch_publish_window(start, end, transport=transport, now=lambda: NOW)

    return fetch, calls


def plan(days=D):
    return staging.WindowPlan(staging.INCREMENTAL, tuple(days), watermark_on_success=days[-1])


# --- Plans -------------------------------------------------------------------------------------


def test_incremental_plan_has_a_48_hour_overlap_of_one_day_windows():
    p = staging.plan_incremental(date(2024, 11, 7), date(2024, 11, 10))

    assert p.days == tuple(D)  # 11-05 .. 11-10: two days before the watermark through today.
    assert (p.kind, p.previous_watermark, p.watermark_on_success) == ("incremental", date(2024, 11, 7), D[-1])
    assert p.plan_id == staging.plan_incremental(date(2024, 11, 7), date(2024, 11, 10)).plan_id
    assert p.plan_id != staging.plan_incremental(date(2024, 11, 8), date(2024, 11, 10)).plan_id


@pytest.mark.parametrize(
    ("watermark", "today", "code"),
    [
        (None, date(2024, 11, 10), "no_watermark"),
        (date(2024, 11, 11), date(2024, 11, 10), "watermark_in_future"),
        (date(2024, 10, 1), date(2024, 11, 10), "gap_too_large"),
    ],
)
def test_incremental_planning_refuses_what_it_cannot_cover(watermark, today, code):
    with pytest.raises(staging.PlanError) as failure:
        staging.plan_incremental(watermark, today)
    assert failure.value.code == code


def test_reconciliation_plan_covers_every_day_once_in_batches():
    plans = staging.plan_reconciliation(date(2024, 1, 1), date(2024, 3, 15), batch_days=31)

    every_day = [day for p in plans for day in p.days]
    assert every_day == [date(2024, 1, 1) + timedelta(days=i) for i in range(75)]  # No gap, no repeat.
    assert [len(p.days) for p in plans] == [31, 31, 13]
    assert [(p.sequence, p.of) for p in plans] == [(1, 3), (2, 3), (3, 3)]
    assert [p.watermark_on_success for p in plans] == [date(2024, 1, 31), date(2024, 3, 2), date(2024, 3, 15)]
    assert {p.kind for p in plans} == {"reconciliation"}


def test_reconciliation_plan_rejects_an_invalid_range():
    with pytest.raises(staging.PlanError) as failure:
        staging.plan_reconciliation(date(2024, 3, 2), date(2024, 3, 1))
    assert failure.value.code == "range_invalid"


# --- Completed batches -------------------------------------------------------------------------


def test_a_completed_batch_keeps_each_response_and_its_watermark():
    fetch, calls = fake_fetch({D[1]: [record(1, D[1])], D[4]: [record(2, D[4]), record(3, D[4])]})
    batch = staging.stage_batch(plan(), fetch=fetch)

    assert calls == D and batch.completed and batch.completed_watermark == D[-1]
    assert [r.start for r in batch.responses] == D  # One response, with provenance, per window.
    assert len({r.response.provenance.payload_sha256 for r in batch.responses}) == 3  # [], 1 rec, 2 recs.
    assert all(r.response.provenance.source_url == client.window_url(r.start, r.end) for r in batch.responses)
    assert batch.empty_days == (D[0], D[2], D[3], D[5])
    assert [(n.notice.source_id, n.status, n.window) for n in batch.notices] == [
        ("1", "new", D[1]),
        ("2", "new", D[4]),
        ("3", "new", D[4]),
    ]


def test_an_all_empty_batch_completes_but_reports_its_empty_days():
    batch = staging.stage_batch(plan(), fetch=fake_fetch({})[0])

    assert batch.completed and batch.notices == ()
    assert batch.counts()["empty_days"] == 6  # The caller judges coverage; nothing here claims it.


def test_overlap_with_the_previous_run_is_unchanged_not_new():
    first_run = staging.stage_batch(plan(D[:4]), fetch=fake_fetch({D[2]: [record(1, D[2])]})[0])
    known = {
        n.notice.source_id: staging.KnownRevision(n.notice.content_hash, n.notice.original)
        for n in first_run.notices
    }

    # The next run re-reads D[2] and D[3] (the 48-hour overlap) and adds D[4] and D[5].
    second = staging.stage_batch(
        plan(D[2:]), fetch=fake_fetch({D[2]: [record(1, D[2])], D[5]: [record(9, D[5])]})[0], known=known
    )

    assert second.completed
    assert [(n.notice.source_id, n.status) for n in second.notices] == [("1", "unchanged"), ("9", "new")]
    assert second.counts() == {
        "windows_planned": 4,
        "windows_fetched": 4,
        "empty_days": 2,
        "notices": 2,
        "new": 1,
        "unchanged": 1,
        "amended": 0,
        "overlap_duplicates": 0,
    }


def test_a_republished_record_with_the_same_content_is_kept_once():
    # Seen in two windows of one batch: its LastPublishDate moved between the two fetches only.
    fetch, _ = fake_fetch({D[1]: [record(1, D[1])], D[3]: [record(1, D[3])]})
    batch = staging.stage_batch(plan(), fetch=fetch)

    assert batch.completed and batch.overlap_duplicates == 1
    (kept,) = batch.notices
    assert (kept.window, kept.also_seen_in) == (D[1], (D[3],))


def test_an_amended_notice_is_identified_with_its_changed_fields():
    old = record(1, D[0])
    known = {"1": staging.KnownRevision(content_hash(old), old)}
    remedy = [{"Name": "Return the heater for a full refund (synthetic amendment)."}]
    batch = staging.stage_batch(
        plan(), fetch=fake_fetch({D[2]: [record(1, D[2], Remedies=remedy)]})[0], known=known
    )

    (staged,) = batch.notices
    assert (staged.status, staged.changed_fields) == ("amended", ("Remedies",))
    assert batch.completed


def test_known_revisions_can_be_a_lookup_function():
    old = record(1, D[0])
    seen = []

    def lookup(source_id):
        seen.append(source_id)
        return staging.KnownRevision(content_hash(old)) if source_id == "1" else None

    batch = staging.stage_batch(
        plan(), fetch=fake_fetch({D[2]: [record(1, D[2]), record(2, D[2])]})[0], known=lookup
    )

    assert [(n.notice.source_id, n.status) for n in batch.notices] == [("1", "unchanged"), ("2", "new")]
    assert seen == ["1", "2"]


# --- Failed batches: no watermark --------------------------------------------------------------


def assert_failed(batch, code, window):
    assert batch.error_code == code and batch.failed_window == window
    assert not batch.completed and batch.completed_watermark is None


def test_a_failed_window_stops_the_batch_without_a_watermark():
    fetch, calls = fake_fetch({D[1]: [record(1, D[1])], D[2]: (503, "text/html", b"<html>busy</html>")})
    batch = staging.stage_batch(plan(), fetch=fetch)

    assert_failed(batch, "http_status", D[2])
    assert calls == D[:3]  # Nothing after the failure is fetched.
    assert [r.start for r in batch.responses] == D[:2]  # Kept for diagnostics only.


def test_a_conflicting_record_fails_the_batch():
    fetch, _ = fake_fetch(
        {D[1]: [record(1, D[1])], D[3]: [record(1, D[3], Title="A different title (synthetic)")]}
    )

    assert_failed(staging.stage_batch(plan(), fetch=fetch), "conflicting_record", D[3])


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"[" + b" " * client.MAX_RESPONSE_BYTES + b"]", "too_large"),
        ([minimal_record(i, D[2]) for i in range(1, client.MAX_RECORDS + 2)], "too_many_records"),
    ],
    ids=["oversized_bytes", "too_many_records"],
)
def test_an_oversized_single_day_fails_and_cannot_be_split(body, code):
    batch = staging.stage_batch(plan(), fetch=fake_fetch({D[2]: body})[0])

    assert_failed(batch, code, D[2])
    assert "cannot be split further" in batch.error


@pytest.mark.parametrize(
    ("spec", "code"),
    [
        ([record(1, D[3])], "outside_window"),  # A record published on another day: filter ignored?
        (b"<!DOCTYPE html><html>maintenance</html>", "html_body"),
        ([record(1, D[2], RecallID="1")], "missing_essential_field"),
    ],
    ids=["outside_window", "html_200", "schema_change"],
)
def test_any_unexpected_response_fails_the_batch(spec, code):
    assert_failed(staging.stage_batch(plan(), fetch=fake_fetch({D[2]: spec})[0]), code, D[2])


def test_a_fetch_that_answers_for_the_wrong_window_fails_the_batch():
    def wrong(start, end):
        nxt = start + timedelta(days=1)
        return client.fetch_publish_window(
            nxt, nxt, transport=lambda url, **_: client.RawResponse(200, "application/json", b"[]", url)
        )

    assert_failed(staging.stage_batch(plan(), fetch=wrong), "window_mismatch", D[0])
