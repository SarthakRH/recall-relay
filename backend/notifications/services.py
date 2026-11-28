from django.db import IntegrityError, models, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from accounts.models import Tenant, User
from common.scoping import TenantContext, parse_uuid
from notifications.models import Notification


def create_notification(
    *,
    tenant: Tenant,
    recipient: User,
    action: str,
    case,
    task=None,
    actor: User | None = None,
    dedupe_key: str | None = None,
) -> Notification:
    """Create a notification transactionally with the originating action, deduplicating repeats.

    Never copies evidence text, questions, or secrets into the notification payload.
    """
    if not dedupe_key:
        ref_id = task.id if task else case.id
        dedupe_key = f"{tenant.id}:{action}:{ref_id}:{recipient.id}"

    try:
        with transaction.atomic():
            notification, _ = Notification.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "tenant": tenant,
                    "recipient": recipient,
                    "actor": actor,
                    "action": action,
                    "case": case,
                    "task": task,
                },
            )
            return notification
    except IntegrityError:
        return Notification.objects.get(dedupe_key=dedupe_key)


def _recheck_active_membership(ctx: TenantContext) -> None:
    """Ensure the user's membership in this workspace has not been revoked."""
    if ctx.membership.revoked_at is not None or not ctx.user.is_active or not ctx.membership.is_active:
        raise PermissionDenied("You no longer have access to this workspace.", code="no_active_membership")


def list_notifications(
    ctx: TenantContext,
    *,
    unread_only: bool = False,
) -> models.QuerySet[Notification]:
    """Return notifications for the authenticated user in the current workspace."""
    _recheck_active_membership(ctx)
    qs = (
        Notification.objects.filter(
            tenant=ctx.tenant,
            recipient=ctx.user,
        )
        .select_related("case__inventory_item", "task", "actor")
        .order_by("-created_at", "-id")
    )
    if unread_only:
        qs = qs.filter(read_at__isnull=True)
    return qs


def get_unread_count(ctx: TenantContext) -> int:
    """Return the unread notification count for the current workspace and user."""
    _recheck_active_membership(ctx)
    return Notification.objects.filter(
        tenant=ctx.tenant,
        recipient=ctx.user,
        read_at__isnull=True,
    ).count()


def mark_as_read(ctx: TenantContext, notification_id) -> Notification:
    """Mark a specific notification as read."""
    _recheck_active_membership(ctx)
    notif_uuid = parse_uuid(notification_id)
    if not notif_uuid:
        raise NotFound("Notification not found.")

    notification = (
        Notification.objects.filter(
            pk=notif_uuid,
            tenant=ctx.tenant,
            recipient=ctx.user,
        )
        .select_related("case__inventory_item", "task", "actor")
        .first()
    )
    if notification is None:
        raise NotFound("Notification not found.")

    notification.mark_read()
    return notification


def mark_all_as_read(ctx: TenantContext) -> int:
    """Mark all unread notifications for the user in the current workspace as read."""
    _recheck_active_membership(ctx)
    return Notification.objects.filter(
        tenant=ctx.tenant,
        recipient=ctx.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())


def serialize_notification(n: Notification) -> dict:
    """Serialize a notification safely without exposing text or secrets."""
    case_display = f"Case {n.case_id}"
    item_sku = None
    item_model = None
    try:
        item = n.case.inventory_item
        if item:
            item_sku = item.sku
            item_model = item.model_number
            case_display = f"{item.brand} {item.model_number}" if item.brand else f"Item {item.sku}"
    except Exception:
        pass

    task_status = n.task.status if n.task else None
    is_task_outstanding = bool(n.task and task_status == "open")

    return {
        "id": str(n.id),
        "action": n.action,
        "action_label": n.get_action_display(),
        "actor_email": n.actor.email if n.actor else None,
        "case_id": str(n.case_id),
        "case_display": case_display,
        "case_status": n.case.status,
        "item_sku": item_sku,
        "item_model": item_model,
        "task_id": str(n.task_id) if n.task_id else None,
        "task_status": task_status,
        "is_task_outstanding": is_task_outstanding,
        "read_at": n.read_at.isoformat() if n.read_at else None,
        "is_read": n.read_at is not None,
        "created_at": n.created_at.isoformat(),
    }
