"""T12 Case Assistant endpoints. Views translate HTTP only; no model call runs in a request."""

from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from assistant.agent import MAX_QUESTION_CHARS, cancel_run, run_payload, start_run
from assistant.models import AgentRun
from common.idempotency import run_idempotent
from common.scoping import get_scoped_or_404, scope_to_tenant
from common.views import TenantScopedAPIView


class StartBody(serializers.Serializer):
    question = serializers.CharField(max_length=MAX_QUESTION_CHARS)
    expected_version = serializers.IntegerField(min_value=1)
    parent_run_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class CaseAssistantRunsView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def get(self, request, case_id):
        from cases.selectors import get_case

        case = get_case(self.tenant_ctx, case_id)
        runs = scope_to_tenant(AgentRun.objects.filter(case=case), self.tenant_ctx).order_by("-created_at")[
            :20
        ]
        return Response({"results": [run_payload(r, full=False) for r in runs]})

    def post(self, request, case_id):
        body = StartBody(data=request.data)
        body.is_valid(raise_exception=True)

        def handler():
            run = start_run(
                self.tenant_ctx, case_id, request_id=getattr(request, "request_id", ""), **body.validated_data
            )
            return status.HTTP_202_ACCEPTED, {"run": run_payload(run)}

        return run_idempotent(self.tenant_ctx, request, f"assistant.runs:{case_id}", handler)


class AssistantRunView(TenantScopedAPIView):
    def get(self, request, run_id):
        run = get_scoped_or_404(AgentRun.objects.all(), self.tenant_ctx, run_id)
        return Response({"run": run_payload(run)})


class AssistantRunCancelView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def post(self, request, run_id):
        def handler():
            run = cancel_run(self.tenant_ctx, run_id, request_id=getattr(request, "request_id", ""))
            return status.HTTP_200_OK, {"run": run_payload(run)}

        return run_idempotent(self.tenant_ctx, request, f"assistant.cancel:{run_id}", handler)
