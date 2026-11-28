"""End to end over the real PostgreSQL schema: T00 notice + T00 synthetic CSV -> candidates -> cases."""

import json

import pytest
from django.core.management import call_command
from django.utils import timezone

from cases.models import Candidate, Case
from cases.services import CandidateOutdated, open_case, screen_inventory
from common.models import ImmutableRowError
from common.scoping import TenantContext
from inventory.models import InventoryImport, InventoryItem, InventoryRevision
from inventory.services import ImportHasRowErrors, commit_import, create_import
from recalls import services as recall_services
from recalls.models import Recall, RecallRevision
from tests.conftest import make_member
from tests.t00 import EXPECTED_KIND, T00_MAPPING, csv_bytes

pytestmark = pytest.mark.django_db


@pytest.fixture
def notice(db):
    call_command("load_cpsc_fixture", verbosity=0)
    return Recall.objects.get(recall_number="25036")


@pytest.fixture
def operator_ctx(tenant_a):
    user, membership = make_member(tenant_a, "op@a.test", operator=True)
    return TenantContext(user=user, tenant=tenant_a, membership=membership)


def stage(ctx, data=None, **kwargs):
    return create_import(
        ctx, file_name="syn-heater-batch-001.csv", data=data or csv_bytes(), mapping=T00_MAPPING, **kwargs
    )


def commit(ctx, staged, **kwargs):
    return commit_import(
        ctx,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        **kwargs,
    )


def by_row_ref(outcomes):
    rows = {r.item_id: r for r in outcomes}
    items = InventoryItem.objects.filter(id__in=rows).select_related("current_revision")
    return {item.current_revision.raw_row["row_ref"]: rows[str(item.id)] for item in items}


def test_preview_changes_no_stock(operator_ctx):
    staged = stage(operator_ctx)

    assert staged.status == InventoryImport.Status.PREVIEWED
    assert (staged.row_count, staged.valid_row_count, staged.error_row_count) == (5, 4, 1)
    assert InventoryItem.objects.count() == 0


def test_commit_refuses_row_errors_unless_explicitly_excluded(operator_ctx):
    staged = stage(operator_ctx)

    with pytest.raises(ImportHasRowErrors):
        commit(operator_ctx, staged)
    assert InventoryItem.objects.count() == 0

    summary = commit(operator_ctx, staged, exclude_invalid_rows=True)
    assert summary["items_created"] == 4
    assert [row["row_number"] for row in summary["excluded_rows"]] == [6]
    staged.refresh_from_db()
    assert staged.excluded_rows[0]["errors"][0].startswith("Duplicate external_id '0004170'")


def test_commit_rejects_a_changed_file_or_mapping(operator_ctx):
    from inventory.services import ImportConflict

    staged = stage(operator_ctx)
    with pytest.raises(ImportConflict):
        commit_import(
            operator_ctx,
            staged.id,
            expected_file_sha256="0" * 64,
            expected_mapping_sha256=staged.mapping_sha256,
            exclude_invalid_rows=True,
        )


def test_stored_revisions_preserve_identifiers_exactly(operator_ctx):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)

    revision = InventoryItem.objects.get(external_id="0004170").current_revision
    assert (revision.sku_raw, revision.lot_code_raw, revision.model_raw) == ("0004170", "007-A", "H7131")
    assert revision.observed_at_raw == "2024-02-14"
    assert revision.raw_row["data_origin"] == "SYNTHETIC DEMO DATA - NOT REAL STOCK"
    missing = InventoryItem.objects.get(external_id="0004173").current_revision
    assert (missing.model_raw, missing.model_norm, missing.lot_code_raw) == (None, None, None)


def test_all_five_t00_rows_reach_their_expected_outcome(operator_ctx, notice):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)

    outcomes = by_row_ref(screen_inventory(operator_ctx))

    assert {ref: [c.kind for c in o.candidates] for ref, o in outcomes.items()} == {
        ref: [kind] for ref, kind in EXPECTED_KIND.items()
    }
    # SYN-005 never became stock, so it cannot produce a second case or doubled quantity.
    assert "SYN-005" not in outcomes
    assert InventoryItem.objects.get(external_id="0004170").current_revision.quantity == 4

    for outcome in outcomes.values():
        candidate = outcome.candidates[0]
        assert candidate.recall_revision == notice.current_revision
        assert candidate.reasons["rule_version"] == "match-v2"
        assert candidate.reasons["summary"]

    conflict = outcomes["SYN-003"].candidates[0].reasons
    assert conflict["disagreeing"][0]["inventory_value"] == "H7143"
    missing = outcomes["SYN-004"].candidates[0].reasons
    assert {m["field"] for m in missing["missing"]} >= {"model", "upc"}


def test_screening_compares_short_model_and_date_code_on_a_saved_legacy_notice(operator_ctx, monkeypatch):
    description = 'Synthetic ExampleCo heater TYPE ZX3. Only units with date code "MAR21" are included.'
    payload = json.dumps(
        [
            {
                "RecallID": 990021,
                "RecallNumber": "990021",
                "Title": "Synthetic ExampleCo heater",
                "Description": description,
            }
        ]
    ).encode()
    with monkeypatch.context() as old:
        old.setattr(recall_services, "EXTRACTOR_VERSION", "cpsc-identifiers-v1")
        old.setattr(recall_services, "extract_identifiers", lambda record: [])
        recall_services.ingest_cpsc_payload(
            payload,
            source_url="https://example.test/recalls/990021",
            retrieved_at=timezone.now(),
            payload_label="Synthetic short-model development notice",
        )

    staged = create_import(
        operator_ctx,
        file_name="synthetic-date-codes.csv",
        data=(
            b"external_id,product_name,quantity,location,brand,model,date_code\n"
            b"trial-one,Synthetic heater,1,Demo,ExampleCo,ZX3,MAR21\n"
            b"trial-two,Synthetic heater,1,Demo,ExampleCo,ZX3,\n"
            b"trial-three,Synthetic heater,1,Demo,ExampleCo,ZX3,JUN21\n"
        ),
        mapping={
            field: field
            for field in (
                "external_id",
                "product_name",
                "quantity",
                "location",
                "brand",
                "model",
                "date_code",
            )
        },
    )
    commit(operator_ctx, staged)
    candidates = {outcome.external_id: outcome.candidates[0] for outcome in screen_inventory(operator_ctx)}
    assert {key: candidate.kind for key, candidate in candidates.items()} == {
        "trial-one": "exact",
        "trial-two": "ambiguous",
        "trial-three": "conflicting",
    }
    exact = candidates["trial-one"]
    assert exact.inventory_revision.date_code_raw == "MAR21"
    assert exact.recall_revision.extractor_version == "cpsc-identifiers-v1"
    assert not exact.recall_revision.identifiers.exists()
    assert any(entry["field"] == "date_code" for entry in exact.reasons["matched"])


def test_one_durable_case_per_item_and_recall(operator_ctx, notice):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)
    outcomes = by_row_ref(screen_inventory(operator_ctx))
    candidate = outcomes["SYN-001"].candidates[0]

    case, created = open_case(operator_ctx, candidate.id, reason="Exact listed model")
    again, created_again = open_case(operator_ctx, candidate.id, reason="Clicked twice")

    assert (created, created_again) == (True, False)
    assert again.pk == case.pk
    assert case.status == Case.Status.OPEN and case.version == 1
    assert case.opened_reason == "Exact listed model"
    assert Case.objects.count() == 1


def test_repeated_processing_is_safe(operator_ctx, notice):
    first = stage(operator_ctx)
    commit(operator_ctx, first, exclude_invalid_rows=True)
    replay = commit(operator_ctx, first, exclude_invalid_rows=True)
    assert replay["replayed"] is True

    second = stage(operator_ctx)  # The same file imported again.
    summary = commit(operator_ctx, second, exclude_invalid_rows=True)
    assert (summary["items_created"], summary["revisions_created"], summary["unchanged"]) == (0, 0, 4)

    for _ in range(2):
        outcomes = screen_inventory(operator_ctx)
        for outcome in outcomes:
            for candidate in outcome.candidates:
                open_case(operator_ctx, candidate.id, reason="Screening")
    call_command("load_cpsc_fixture", verbosity=0)

    assert InventoryItem.objects.count() == 4
    assert InventoryRevision.objects.count() == 4
    assert Candidate.objects.count() == 4
    assert Case.objects.count() == 4
    assert RecallRevision.objects.count() == 1


def test_changed_row_appends_a_revision_and_old_candidate_is_stale(operator_ctx, notice):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)
    old = by_row_ref(screen_inventory(operator_ctx))["SYN-002"].candidates[0]

    changed = csv_bytes().replace(
        b"0004171,Govee,Smart Space Heater,H713,", b"0004171,Govee,Smart Space Heater,H7132,"
    )
    summary = commit(operator_ctx, stage(operator_ctx, data=changed), exclude_invalid_rows=True)

    assert (summary["revisions_created"], summary["unchanged"]) == (1, 3)
    item = InventoryItem.objects.get(external_id="0004171")
    assert list(item.revisions.order_by("revision").values_list("model_raw", flat=True)) == ["H713", "H7132"]
    with pytest.raises(CandidateOutdated):
        open_case(operator_ctx, old.id, reason="Old screening")
    fresh = by_row_ref(screen_inventory(operator_ctx))["SYN-002"].candidates[0]
    assert fresh.kind == "exact"


def test_items_absent_from_a_later_file_are_not_deleted(operator_ctx):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)
    header, first_row = csv_bytes().split(b"\n")[:2]
    commit(operator_ctx, stage(operator_ctx, data=header + b"\n" + first_row + b"\n"))

    assert InventoryItem.objects.filter(archived_at__isnull=True).count() == 4


def test_idempotency_key_returns_the_same_staged_import(operator_ctx):
    from inventory.services import IdempotencyConflict

    first = stage(operator_ctx, idempotency_key="k-1")
    assert stage(operator_ctx, idempotency_key="k-1").pk == first.pk
    with pytest.raises(IdempotencyConflict):
        stage(operator_ctx, data=b"external_id,product_name,quantity,location\n", idempotency_key="k-1")


def test_revisions_and_candidates_are_immutable(operator_ctx, notice):
    commit(operator_ctx, stage(operator_ctx), exclude_invalid_rows=True)
    screen_inventory(operator_ctx)
    revision = InventoryRevision.objects.first()
    candidate = Candidate.objects.first()

    revision.quantity = 99
    with pytest.raises(ImmutableRowError):
        revision.save()
    with pytest.raises(ImmutableRowError):
        candidate.delete()
    with pytest.raises(ImmutableRowError):
        notice.current_revision.save()


def test_no_match_uses_non_reassuring_wording(operator_ctx, notice):
    data = b"id,name,qty,loc,brand,model\nX1,Desk fan,1,Bin,Lasko,CD08500\n"
    mapping = {
        "external_id": "id",
        "product_name": "name",
        "quantity": "qty",
        "location": "loc",
        "brand": "brand",
        "model": "model",
    }
    staged = create_import(operator_ctx, file_name="other.csv", data=data, mapping=mapping)
    commit_import(
        operator_ctx,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
    )

    (outcome,) = screen_inventory(operator_ctx)

    assert outcome.candidates == []
    assert outcome.no_match_message.startswith("No candidate found in the screened source set as of ")
    assert "safe" not in outcome.no_match_message.lower()
