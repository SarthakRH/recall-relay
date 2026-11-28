"""Screening, case list and case detail endpoints (master guide §7.3). T05 actions: workflow_views.py."""

from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from accounts.models import Role
from cases.detail import candidate_payload, case_detail, case_summary
from cases.selectors import get_case, list_cases
from cases.services import open_case, screen_inventory
from common.pagination import paginate
from common.scoping import require_role
from common.views import TenantScopedAPIView
from inventory.models import InventoryRevision
from recalls.models import RecallRevision


class ScreeningView(TenantScopedAPIView):
    required_role = Role.OPERATOR

    def post(self, request):
        ctx = self.tenant_ctx
        outcomes = screen_inventory(ctx)
        candidates = [c for o in outcomes for c in o.candidates]
        item_of = dict(
            InventoryRevision.objects.filter(
                id__in={c.inventory_revision_id for c in candidates}
            ).values_list("id", "item_id")
        )
        notices = {
            r.id: r
            for r in RecallRevision.objects.filter(
                id__in={c.recall_revision_id for c in candidates}
            ).select_related("recall")
        }
        case_of_pair = {
            (case.inventory_item_id, case.recall_id): str(case.id)
            for case in list_cases(ctx).only("id", "inventory_item", "recall")
        }

        def candidate_row(c):
            notice = notices[c.recall_revision_id]
            return {
                **candidate_payload(c),
                "recall_number": notice.recall.recall_number,
                "notice_title": notice.title,
                "case_id": case_of_pair.get((item_of[c.inventory_revision_id], notice.recall_id)),
            }

        return Response(
            {
                "screened_at": timezone.now().isoformat(timespec="seconds"),
                "results": [
                    {
                        "item_id": o.item_id,
                        "external_id": o.external_id,
                        "no_match_message": o.no_match_message,
                        "candidates": [candidate_row(c) for c in o.candidates],
                    }
                    for o in outcomes
                ],
            }
        )


class OpenCaseSerializer(serializers.Serializer):
    candidate_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)


class CaseListView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def get(self, request):
        queryset = list_cases(self.tenant_ctx).select_related(
            "last_candidate",
            "inventory_item",
            "last_screened_inventory_revision",
            "last_screened_recall_revision",
            "recall",
        )
        return Response(paginate(request, queryset, self.tenant_ctx, scope="cases", serialize=case_summary))

    def post(self, request):
        require_role(self.tenant_ctx, Role.OPERATOR)
        body = OpenCaseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        case, created = open_case(
            self.tenant_ctx,
            body.validated_data["candidate_id"],
            reason=body.validated_data["reason"],
            request_id=getattr(request, "request_id", ""),
        )
        return Response(
            {"case": case_summary(get_case(self.tenant_ctx, case.id)), "created": created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class CaseDetailView(TenantScopedAPIView):
    def get(self, request, case_id):
        return Response(case_detail(self.tenant_ctx, get_case(self.tenant_ctx, case_id)))
