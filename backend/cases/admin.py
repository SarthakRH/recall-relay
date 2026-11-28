from django.contrib import admin

from cases.models import Candidate, Case
from common.admin import ReadOnlyAdmin


@admin.register(Candidate)
class CandidateAdmin(ReadOnlyAdmin):
    list_display = (
        "id",
        "kind",
        "tenant",
        "inventory_revision",
        "recall_revision",
        "rule_version",
        "created_at",
    )
    list_filter = ("tenant", "kind", "rule_version")


@admin.register(Case)
class CaseAdmin(ReadOnlyAdmin):
    list_display = ("id", "tenant", "inventory_item", "recall", "status", "version", "updated_at")
    list_filter = ("tenant", "status")
