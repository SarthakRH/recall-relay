from django.contrib import admin

from common.admin import ReadOnlyAdmin
from recalls.models import Recall, RecallIdentifier, RecallRevision


class RecallIdentifierInline(admin.TabularInline):
    model = RecallIdentifier
    fields = (
        "kind",
        "value_raw",
        "source_field",
        "span_start",
        "span_end",
        "qualifier",
        "range_wording",
        "quote",
    )
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Recall)
class RecallAdmin(ReadOnlyAdmin):
    list_display = ("recall_number", "source", "external_id", "current_revision", "updated_at")


@admin.register(RecallRevision)
class RecallRevisionAdmin(ReadOnlyAdmin):
    list_display = ("recall", "revision", "last_publish_date", "retrieved_at", "extractor_version")
    inlines = [RecallIdentifierInline]


@admin.register(RecallIdentifier)
class RecallIdentifierAdmin(ReadOnlyAdmin):
    list_display = ("value_raw", "kind", "source_field", "span_start", "qualifier", "revision")
    list_filter = ("kind",)
