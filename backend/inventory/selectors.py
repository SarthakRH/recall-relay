"""Tenant-scoped reads. Every selector requires a TenantContext."""

from django.db.models import QuerySet

from common.scoping import TenantContext, get_scoped_or_404, scope_to_tenant
from inventory.models import InventoryImport, InventoryItem, InventoryRevision


def active_items(ctx: TenantContext) -> QuerySet[InventoryItem]:
    return (
        scope_to_tenant(InventoryItem.objects.select_related("current_revision"), ctx)
        .filter(archived_at__isnull=True, current_revision__isnull=False)
        .order_by("created_at", "id")
    )


def get_item(ctx: TenantContext, item_id) -> InventoryItem:
    return get_scoped_or_404(InventoryItem.objects.select_related("current_revision"), ctx, item_id)


def item_revisions(ctx: TenantContext, item_id) -> QuerySet[InventoryRevision]:
    item = get_item(ctx, item_id)
    return scope_to_tenant(InventoryRevision.objects.filter(item=item), ctx).order_by("revision")


def get_import(ctx: TenantContext, import_id) -> InventoryImport:
    return get_scoped_or_404(InventoryImport.objects.all(), ctx, import_id)
