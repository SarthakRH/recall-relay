import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from rest_framework.exceptions import NotFound, PermissionDenied

from cases.models import Candidate, Case
from cases.selectors import get_candidate, get_case, list_candidates, list_cases
from cases.services import open_case, screen_inventory
from common.scoping import TenantContext
from inventory.models import InventoryItem, InventoryRevision
from inventory.selectors import active_items, get_import, get_item, item_revisions
from inventory.services import commit_import, create_import
from tests.conftest import make_member
from tests.t00 import T00_MAPPING, csv_bytes

pytestmark = pytest.mark.django_db


def ctx_for(tenant, email, **roles):
    user, membership = make_member(tenant, email, **roles)
    return TenantContext(user=user, tenant=tenant, membership=membership)


@pytest.fixture
def world(tenant_a, tenant_b):
    """Tenant A has imported, screened and opened a case. Tenant B has an operator and nothing else."""
    call_command("load_cpsc_fixture", verbosity=0)
    a = ctx_for(tenant_a, "op@a.test", operator=True)
    b = ctx_for(tenant_b, "op@b.test", operator=True)
    staged = create_import(a, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
    commit_import(
        a,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        exclude_invalid_rows=True,
    )
    candidate = screen_inventory(a)[0].candidates[0]
    case, _ = open_case(a, candidate.id, reason="Tenant A case")
    return {
        "a": a,
        "b": b,
        "import": staged,
        "candidate": candidate,
        "case": case,
        "item": InventoryItem.objects.filter(tenant=tenant_a).first(),
    }


def test_other_tenant_cannot_read_any_tenant_a_record(world):
    b = world["b"]
    for read, object_id in [
        (get_item, world["item"].id),
        (item_revisions, world["item"].id),
        (get_import, world["import"].id),
        (get_candidate, world["candidate"].id),
        (get_case, world["case"].id),
    ]:
        with pytest.raises(NotFound):
            read(b, object_id)

    assert list(active_items(b)) == []
    assert list(list_cases(b)) == []
    assert list(list_candidates(b)) == []


def test_other_tenant_cannot_commit_or_open_tenant_a_work(world):
    b, staged = world["b"], world["import"]

    with pytest.raises(NotFound):
        commit_import(
            b,
            staged.id,
            expected_file_sha256=staged.file_sha256,
            expected_mapping_sha256=staged.mapping_sha256,
        )
    with pytest.raises(NotFound):
        open_case(b, world["candidate"].id, reason="Cross-tenant attempt")
    assert Case.objects.count() == 1


def test_screening_other_tenant_sees_only_its_own_stock(world):
    assert screen_inventory(world["b"]) == []
    assert Candidate.objects.filter(tenant=world["b"].tenant).count() == 0


def test_same_external_id_in_two_tenants_is_two_separate_items(world):
    b = world["b"]
    staged = create_import(b, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
    commit_import(
        b,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        exclude_invalid_rows=True,
    )

    assert InventoryItem.objects.filter(external_id="0004170").count() == 2
    assert {i.tenant_id for i in active_items(b)} == {b.tenant.id}


@pytest.mark.parametrize("roles", [{"reviewer": True}, {"owner": True}, {"reviewer": True, "owner": True}])
def test_non_operators_cannot_import_screen_or_open_cases(world, tenant_a, roles):
    ctx = ctx_for(tenant_a, "nonop@a.test", **roles)

    with pytest.raises(PermissionDenied):
        create_import(ctx, file_name="x.csv", data=csv_bytes(), mapping=T00_MAPPING)
    with pytest.raises(PermissionDenied):
        screen_inventory(ctx)
    with pytest.raises(PermissionDenied):
        open_case(ctx, world["candidate"].id, reason="Not an operator")


def test_database_rejects_a_revision_pointing_at_another_tenants_item(world):
    item_a = world["item"]
    template = item_a.current_revision
    with pytest.raises(IntegrityError, match="inventory_rev_item_same_tenant"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        InventoryRevision.objects.create(
            tenant=world["b"].tenant,
            item=item_a,
            revision=99,
            content_hash="x" * 64,
            product_name="Cross-tenant",
            quantity=1,
            location="Nowhere",
            raw_row={},
            source_import=template.source_import,
            source_row_number=1,
            created_by=world["b"].user,
        )


def test_database_rejects_a_case_linking_another_tenants_item(world):
    case = world["case"]
    with (
        pytest.raises(
            IntegrityError,
            match="cases_case_item_same_tenant|cases_case_candidate_same_tenant|audit_event_case_same_tenant",
        ),
        transaction.atomic(),
    ):
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(
                "UPDATE cases_case SET tenant_id = %s WHERE id = %s", [world["b"].tenant.id, case.id]
            )
