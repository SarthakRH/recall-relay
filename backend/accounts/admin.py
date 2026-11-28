"""Django admin registrations and privileged access policy (master guide §7.2; T07).

Explicit Django Admin Policy:
The Django admin interface is disabled at the routing level (not mounted in `config.urls`)
for this checkpoint. Administrative operations and user/membership mutations must proceed through
tenant-scoped, authenticated, and MFA-verified API endpoints or documented offline support processes.
Unverified Django admin sessions cannot be used to bypass tenant scoping, role checks, or MFA policies.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from accounts.models import Membership, Tenant, User


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "mode", "created_at")
    search_fields = ("name", "slug")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "tenant", "is_operator", "is_reviewer", "is_owner", "revoked_at")
    list_filter = ("tenant", "is_operator", "is_reviewer", "is_owner")
    search_fields = ("user__email", "tenant__name")
    readonly_fields = ("id", "created_at", "updated_at")
    raw_id_fields = ("user", "revoked_by")


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "is_active", "is_staff", "date_joined")
    search_fields = ("email",)
    readonly_fields = ("date_joined", "last_login")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Status", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),)
