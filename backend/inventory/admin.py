from django.contrib import admin

from common.admin import ReadOnlyAdmin
from inventory.models import InventoryImport, InventoryItem, InventoryRevision


@admin.register(InventoryImport)
class InventoryImportAdmin(ReadOnlyAdmin):
    list_display = (
        "file_name",
        "tenant",
        "status",
        "row_count",
        "valid_row_count",
        "error_row_count",
        "created_at",
    )
    list_filter = ("tenant", "status")
    exclude = ("source_bytes",)


@admin.register(InventoryItem)
class InventoryItemAdmin(ReadOnlyAdmin):
    list_display = ("external_id", "tenant", "current_revision", "archived_at", "updated_at")
    list_filter = ("tenant",)
    search_fields = ("external_id",)


@admin.register(InventoryRevision)
class InventoryRevisionAdmin(ReadOnlyAdmin):
    list_display = ("item", "revision", "tenant", "brand_raw", "model_raw", "alternate_model_raw", "quantity")
    list_filter = ("tenant",)
    search_fields = ("item__external_id", "model_norm", "brand_norm")
