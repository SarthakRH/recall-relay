from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework.views import APIView

from accounts.models import Role
from common.scoping import require_role, resolve_tenant_context


@require_GET
@never_cache
def health_live(request):
    """Unauthenticated liveness check. Touches no database and reveals no configuration."""
    return JsonResponse({"status": "ok"})


class TenantScopedAPIView(APIView):
    """Base view: authenticated user, selected tenant with an active membership, optional role.

    Subclasses read `self.tenant_ctx` and must scope every query through it.
    """

    required_role: Role | None = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.tenant_ctx = resolve_tenant_context(request)
        if self.required_role is not None:
            require_role(self.tenant_ctx, self.required_role)
