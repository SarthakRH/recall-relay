from django.contrib import admin


class ReadOnlyAdmin(admin.ModelAdmin):
    """Inspection only. Records change through services, never by editing in admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
