"""Case notice provenance comes from stored provenance, never a hardcoded fixture claim.

SYNTHETIC notices and stock only; feed responses are injected through fake HTTP and the real
feed persistence path. No live CPSC request.
"""

import json
from datetime import UTC, datetime, timedelta

import jsonschema
import pytest
from django.db import transaction

from cases.detail import notice_payload, notice_provenance
from recalls import feed
from recalls.cpsc_staging import plan_reconciliation
from recalls.models import FeedResponse, FeedRun, Recall, RecallRevision
from recalls.services import ingest_cpsc_payload
from tests.conftest import make_member, signed_in
from tests.integration.test_t09_feed_ingestion import D, FakeHttp, record, storage  # noqa: F401
from tests.integration.test_t10_rescreen import make_current, world  # noqa: F401
from tests.openapi_spec import SPEC

pytestmark = pytest.mark.django_db(transaction=True)
T = [datetime(2026, 10, 25, h, 0, tzinfo=UTC) for h in range(1, 8)]


def ingest(store, content, at):
    plan = plan_reconciliation(D[0], D[0])[0]
    transport = FakeHttp({D[0]: [content]})
    fetched = feed.fetch_plan(
        plan, FeedRun.Kind.RECONCILIATION, transport=transport, storage=store, now=lambda: at
    )
    with transaction.atomic():
        return feed.persist_completed(fetched)


def test_saved_fixture_is_labelled_as_a_saved_fixture():
    ingest_cpsc_payload(
        json.dumps([record(92001, D[0])]).encode(),
        source_url="https://example.test/synthetic",
        retrieved_at=T[0],
        payload_label="SYNTHETIC fixture file",
    )
    revision = RecallRevision.objects.get()
    recall = Recall.objects.get()
    provenance = notice_payload(revision, is_current=True, publication=recall.current_publication)[
        "provenance"
    ]
    assert provenance["kind"] == "saved_fixture" and provenance["feed_response"] is None
    assert provenance["note"].startswith("Saved fixture (SYNTHETIC fixture file)")
    assert "not live monitoring" in provenance["note"]
    assert provenance["revision_retrieved_at"] == T[0].isoformat()
    assert provenance["publication"]["generation"] == 1 and provenance["publication"]["is_current"] is True


def test_feed_revision_names_its_stored_response_without_claiming_coverage(storage):  # noqa: F811
    ingest(storage, record(92002, D[0]), T[1])
    revision = RecallRevision.objects.get()
    response = FeedResponse.objects.get()
    payload = notice_payload(revision, is_current=True, publication=revision.recall.current_publication)
    provenance = payload["provenance"]
    assert provenance["kind"] == "feed_response" and payload["coverage_note"] == provenance["note"]
    assert provenance["feed_response"] == {
        "response_id": str(response.id),
        "run_id": str(response.run_id),
        "window_start": D[0].isoformat(),
        "window_end": D[0].isoformat(),
        "request_url": response.request_url,
        "http_status": 200,
        "retrieved_at": T[1].isoformat(),
        "payload_sha256": response.payload_sha256,
    }
    note = provenance["note"]
    assert "Saved fixture" not in note and f"window {D[0].isoformat()}" in note
    assert "not complete history" in note and "does not guarantee live monitoring" in note
    assert provenance["publication"]["observed_at"] == T[1].isoformat()


def test_reused_revision_keeps_its_old_retrieval_and_takes_the_newer_publication_observation(storage):  # noqa: F811
    a, b = record(92003, D[0]), record(92003, D[0], Remedies=[{"Name": "SYNTHETIC: B remedy"}])
    ingest(storage, a, T[0])
    ingest(storage, b, T[1])
    ingest(storage, a, T[3])  # A -> B -> A: generation 3 reuses revision 1.
    recall = Recall.objects.get()
    rev_a, rev_b = recall.revisions.order_by("revision")
    gen = {p.generation: p for p in recall.publications.all()}

    current = notice_provenance(rev_a, gen[3])
    assert current["revision_retrieved_at"] == T[0].isoformat()  # Immutable, older.
    assert current["feed_response"]["retrieved_at"] == T[0].isoformat()
    assert current["publication"]["generation"] == 3
    assert current["publication"]["observed_at"] == T[3].isoformat()  # Newer, from the publication.
    assert current["publication"]["latest_observed_at"] == T[3].isoformat()

    ingest(storage, a, T[5])  # Identical repeat: only the latest observation moves.
    recall.refresh_from_db()
    current = notice_provenance(rev_a, recall.current_publication)
    assert current["publication"]["observed_at"] == T[3].isoformat()
    assert current["publication"]["latest_observed_at"] == T[5].isoformat()

    # An older screened revision shows its own publication, never the newer current one's times.
    older = notice_provenance(rev_b, gen[2])
    assert older["publication"]["generation"] == 2 and older["publication"]["is_current"] is False
    assert older["publication"]["observed_at"] == T[1].isoformat()
    assert older["publication"]["latest_observed_at"] is None
    assert T[3].isoformat() not in json.dumps(older) and T[5].isoformat() not in json.dumps(older)
    # A publication of another revision is never attached.
    assert notice_provenance(rev_a, gen[2])["publication"] is None


def test_case_detail_for_an_older_screened_revision_uses_its_own_publication(world, api_client):  # noqa: F811
    tenant, user, _, recall, old, _, _, case, _, _ = world
    make_member(tenant, user.email, operator=True, user=user)
    newer = RecallRevision.objects.create(
        recall=recall,
        revision=2,
        content_hash="f" * 64,
        original_record={"Products": [{"Name": "Synthetic newer"}], "Remedies": [{"Name": "Newer"}]},
        payload_sha256="b" * 64,
        payload_label="synthetic newer",
        source_url="https://synthetic.invalid/",
        retrieved_at=old.retrieved_at + timedelta(hours=5),
        title="Synthetic newer",
        description="Synthetic newer notice",
        extractor_version="test",
    )
    published = make_current(recall, newer)  # Not yet re-screened: the case still shows revision 1.
    signed_in(api_client, user, tenant)

    response = api_client.get(f"/api/v1/cases/{case.pk}")
    assert response.status_code == 200
    notice = response.json()["notice"]
    # The provenance subschema only: T10's synthetic candidate reasons are deliberately minimal.
    detail = SPEC["components"]["schemas"]["CaseDetail"]["allOf"][1]
    jsonschema.validate(notice["provenance"], detail["properties"]["notice"]["properties"]["provenance"])
    assert notice["revision"] == 1 and notice["is_current"] is False
    provenance = notice["provenance"]
    assert provenance["kind"] == "saved_fixture"  # Synthetic rows without a stored feed response.
    assert provenance["publication"]["generation"] == 1 and provenance["publication"]["is_current"] is False
    assert provenance["publication"]["latest_observed_at"] is None
    assert published.observed_at.isoformat() not in json.dumps(provenance)
