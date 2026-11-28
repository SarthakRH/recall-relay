from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import paginate
from common.scoping import resolve_tenant_context
from notifications.services import (
    get_unread_count,
    list_notifications,
    mark_all_as_read,
    mark_as_read,
    serialize_notification,
)


class NotificationListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ctx = resolve_tenant_context(request)
        unread_only = request.query_params.get("unread_only", "").lower() in (
            "true",
            "1",
        ) or request.query_params.get("unread", "").lower() in ("true", "1")

        qs = list_notifications(ctx, unread_only=unread_only)
        page = paginate(
            request,
            qs,
            ctx,
            scope="notifications",
            serialize=serialize_notification,
        )
        page["unread_count"] = get_unread_count(ctx)
        return Response(page)


class NotificationUnreadCountView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ctx = resolve_tenant_context(request)
        return Response({"unread_count": get_unread_count(ctx)})


class NotificationMarkReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, notification_id):
        ctx = resolve_tenant_context(request)
        notification = mark_as_read(ctx, notification_id)
        return Response(serialize_notification(notification))


class NotificationMarkAllReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ctx = resolve_tenant_context(request)
        count = mark_all_as_read(ctx)
        return Response(
            {"marked_read": count, "unread_count": 0},
            status=status.HTTP_200_OK,
        )
