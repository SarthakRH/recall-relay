from django.urls import path

from notifications.views import (
    NotificationListView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    NotificationUnreadCountView,
)

urlpatterns = [
    path("notifications", NotificationListView.as_view(), name="notification-list"),
    path(
        "notifications/unread-count", NotificationUnreadCountView.as_view(), name="notification-unread-count"
    ),
    path(
        "notifications/mark-all-read",
        NotificationMarkAllReadView.as_view(),
        name="notification-mark-all-read",
    ),
    path(
        "notifications/<uuid:notification_id>/read",
        NotificationMarkReadView.as_view(),
        name="notification-mark-read",
    ),
]
