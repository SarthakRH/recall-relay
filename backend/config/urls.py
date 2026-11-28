"""URL configuration for Recall Relay.

Explicit Django Admin Policy (master guide §7.2; T07):
The Django admin route (`admin.site.urls`) is explicitly disabled and not mounted for this
checkpoint. This policy ensures that platform and tenant administration cannot bypass workspace
tenant scoping, role boundaries, or verified multi-factor authentication. Privileged administration
and staff recovery require verified identity and owner support processes rather than unverified
admin interface access.
"""

from django.urls import include, path

from common.views import health_live

urlpatterns = [
    path("api/v1/health/live", health_live, name="health-live"),
    path("api/v1/", include("accounts.urls")),
    path("api/v1/", include("inventory.urls")),
    path("api/v1/", include("cases.urls")),
    path("api/v1/", include("assistant.urls")),
    path("api/v1/", include("recalls.urls")),
    path("api/v1/", include("notifications.urls")),
]
