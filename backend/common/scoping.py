"""Server-side tenant scoping (master guide §6.1, §7.1-7.2).

The selected tenant lives in the server-side session, and every request re-checks it
against an active membership. Tenant IDs in request bodies, query strings or headers
are never trusted for scoping.
"""

import uuid
from dataclasses import dataclass

from django.db.models import QuerySet
from rest_framework.exceptions import NotAuthenticated, NotFound, PermissionDenied

from accounts.models import Membership, Role, Tenant, User

SESSION_TENANT_KEY = "selected_tenant_id"


@dataclass(frozen=True)
class TenantContext:
    user: User
    tenant: Tenant
    membership: Membership

    def has_role(self, role: Role) -> bool:
        return self.membership.has_role(role)


def parse_uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def get_active_membership(user, tenant_id) -> Membership | None:
    """Return the user's active membership in the tenant, or None. Never raises for bad IDs."""
    tenant_uuid = parse_uuid(tenant_id)
    if tenant_uuid is None or not user.is_authenticated or not user.is_active:
        return None
    return (
        Membership.objects.select_related("tenant")
        .filter(user=user, tenant_id=tenant_uuid, revoked_at__isnull=True)
        .first()
    )


def active_memberships_for(user) -> QuerySet[Membership]:
    return (
        Membership.objects.select_related("tenant")
        .filter(user=user, revoked_at__isnull=True)
        .order_by("tenant__name", "tenant__id")
    )


def resolve_tenant_context(request) -> TenantContext:
    """Build the tenant context for this request from the session and a live membership check."""
    user = request.user
    if not user or not user.is_authenticated:
        raise NotAuthenticated()
    selected = request.session.get(SESSION_TENANT_KEY)
    if not selected:
        raise PermissionDenied("Select a workspace first.", code="tenant_not_selected")
    membership = get_active_membership(user, selected)
    if membership is None:
        request.session.pop(SESSION_TENANT_KEY, None)
        raise PermissionDenied("You no longer have access to this workspace.", code="no_active_membership")
    return TenantContext(user=user, tenant=membership.tenant, membership=membership)


def require_role(ctx: TenantContext, role: Role) -> None:
    if not ctx.has_role(role):
        raise PermissionDenied(f"This action requires the {role.label} role.", code="role_required")
    if role in (Role.REVIEWER, Role.OWNER):
        if not getattr(ctx.user, "is_verified", lambda: False)():
            raise PermissionDenied("MFA verification required.", code="mfa_required")


def scope_to_tenant(queryset: QuerySet, ctx: TenantContext) -> QuerySet:
    return queryset.filter(tenant_id=ctx.tenant.id)


def get_scoped_or_404(queryset: QuerySet, ctx: TenantContext, object_id):
    """Fetch one tenant-owned object. Other tenants' objects look identical to missing ones."""
    object_uuid = parse_uuid(object_id)
    obj = scope_to_tenant(queryset, ctx).filter(pk=object_uuid).first() if object_uuid else None
    if obj is None:
        raise NotFound()
    return obj
