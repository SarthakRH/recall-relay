"""Read-only assistant prototype endpoint (ADR-0003, proposed). Views translate HTTP only.

No Idempotency-Key: `run_idempotent` wraps its handler in a transaction, and the model call
must not run inside one (§6.4 rule 4). Each POST is a new question, bounded by the ledger cap.
"""

from rest_framework import serializers
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from assistant.client import OpenRouterClient
from assistant.context import MAX_QUESTION_CHARS
from assistant.services import explain_case
from common.views import TenantScopedAPIView


def get_client():
    """The live client. Tests replace this; checkpoint 3 never sends a real request."""
    return OpenRouterClient()


class ExplainBody(serializers.Serializer):
    question = serializers.CharField(max_length=MAX_QUESTION_CHARS)


class CaseExplainView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def post(self, request, case_id):
        body = ExplainBody(data=request.data)
        body.is_valid(raise_exception=True)
        result = explain_case(self.tenant_ctx, case_id, body.validated_data["question"], client=get_client())
        return Response(result)
