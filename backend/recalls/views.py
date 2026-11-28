"""Feed status endpoint (master guide §7.3: GET /feed-status, any member)."""

from rest_framework.response import Response

from common.views import TenantScopedAPIView
from recalls.feed_status import feed_status


class FeedStatusView(TenantScopedAPIView):
    def get(self, request):
        return Response(feed_status(self.tenant_ctx.tenant))
