"""T05 endpoints (master guide §7.3). Views translate HTTP; cases/workflow.py enforces the rules."""

from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from cases import workflow
from cases.detail import case_detail
from cases.models import CaseResolution, Evidence, EvidenceTask
from cases.selectors import get_case
from common.idempotency import run_idempotent
from common.pagination import paginate
from common.scoping import scope_to_tenant
from common.views import TenantScopedAPIView


def _rid(request) -> str:
    return getattr(request, "request_id", "")


class Versioned(serializers.Serializer):
    expected_version = serializers.IntegerField(min_value=1)


class EvidenceBody(Versioned):
    text = serializers.CharField(max_length=workflow.MAX_TEXT, trim_whitespace=False)
    origin = serializers.ChoiceField(choices=Evidence.Origin.choices)
    origin_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    captured_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class TaskBody(Versioned):
    question = serializers.CharField(max_length=1000)
    requested_fields = serializers.ListField(
        child=serializers.ChoiceField(choices=EvidenceTask.Field.choices)
    )
    assignee_id = serializers.UUIDField()
    due_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class ReplyBody(Versioned):
    text = serializers.CharField(max_length=workflow.MAX_TEXT, trim_whitespace=False)
    captured_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class ProposalBody(Versioned):
    type = serializers.ChoiceField(choices=[("internal_hold", "Internal application hold")])
    reason = serializers.CharField(max_length=1000)
    quantity = serializers.IntegerField(min_value=1)
    assignee_id = serializers.UUIDField()
    evidence_ids = serializers.ListField(child=serializers.UUIDField(), max_length=12)


class DecisionBody(Versioned):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    proposal_digest = serializers.RegexField(r"^[0-9a-f]{64}$")
    reason = serializers.CharField(max_length=1000)


class AcknowledgementBody(serializers.Serializer):
    text = serializers.CharField(max_length=2000)
    occurred_at = serializers.DateTimeField()
    evidence_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=12
    )


class CloseBody(Versioned):
    resolution = serializers.ChoiceField(choices=CaseResolution.choices)
    reason = serializers.CharField(max_length=2000)
    evidence_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=12
    )


class ReopenBody(Versioned):
    reason = serializers.CharField(max_length=2000)


def _valid(serializer_class, request) -> dict:
    body = serializer_class(data=request.data)
    body.is_valid(raise_exception=True)
    return body.validated_data


class _WorkflowView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def keyed(self, request, route: str, handler):
        return run_idempotent(self.tenant_ctx, request, route, handler)

    def case_result(self, case_id, code=status.HTTP_200_OK, **extra):
        return code, {**extra, "case": case_detail(self.tenant_ctx, get_case(self.tenant_ctx, case_id))}


class CaseEvidenceView(_WorkflowView):
    def post(self, request, case_id):
        data = _valid(EvidenceBody, request)

        def handler():
            evidence = workflow.add_evidence(self.tenant_ctx, case_id, request_id=_rid(request), **data)
            return self.case_result(case_id, status.HTTP_201_CREATED, evidence_id=str(evidence.id))

        return self.keyed(request, f"cases.evidence:{case_id}", handler)


class CaseTaskView(_WorkflowView):
    def post(self, request, case_id):
        data = _valid(TaskBody, request)
        data["assignee_id"] = str(data["assignee_id"])

        def handler():
            task = workflow.request_evidence(self.tenant_ctx, case_id, request_id=_rid(request), **data)
            return self.case_result(case_id, status.HTTP_201_CREATED, task_id=str(task.id))

        return self.keyed(request, f"cases.task:{case_id}", handler)


class TaskReplyView(_WorkflowView):
    def post(self, request, task_id):
        data = _valid(ReplyBody, request)

        def handler():
            evidence = workflow.reply_to_task(self.tenant_ctx, task_id, request_id=_rid(request), **data)
            return self.case_result(evidence.case_id, status.HTTP_201_CREATED, evidence_id=str(evidence.id))

        return self.keyed(request, f"tasks.reply:{task_id}", handler)


class MyTasksView(TenantScopedAPIView):
    def get(self, request):
        tasks = scope_to_tenant(
            EvidenceTask.objects.select_related("case__inventory_item", "case__recall"), self.tenant_ctx
        ).filter(assignee=self.tenant_ctx.user)

        def serialize(task):
            return {
                "id": str(task.id),
                "status": task.status,
                "question": task.question,
                "requested_fields": task.requested_fields,
                "case_id": str(task.case_id),
                "external_id": task.case.inventory_item.external_id,
                "recall_number": task.case.recall.recall_number,
                "due_at": task.due_at.isoformat() if task.due_at else None,
                "created_at": task.created_at.isoformat(),
            }

        return Response(paginate(request, tasks, self.tenant_ctx, scope="tasks", serialize=serialize))


class CaseProposalView(_WorkflowView):
    def post(self, request, case_id):
        data = _valid(ProposalBody, request)
        data.pop("type")
        data["evidence_ids"] = [str(i) for i in data["evidence_ids"]]
        data["assignee_id"] = str(data["assignee_id"])
        proposal = workflow.draft_hold_proposal(self.tenant_ctx, case_id, request_id=_rid(request), **data)
        code, body = self.case_result(case_id, status.HTTP_201_CREATED, proposal_id=str(proposal.id))
        return Response(body, status=code)


class ProposalDecisionView(_WorkflowView):
    def post(self, request, proposal_id):
        data = _valid(DecisionBody, request)

        def handler():
            result = workflow.decide_proposal(self.tenant_ctx, proposal_id, request_id=_rid(request), **data)
            hold = result.get("hold")
            return self.case_result(
                result["case"].id,
                decision=data["decision"],
                application_action_status="committed" if hold else "none",
                physical_acknowledgement_status="pending" if hold else "not_applicable",
                hold_id=str(hold.id) if hold else None,
            )

        return self.keyed(request, f"proposals.decision:{proposal_id}", handler)


class AcknowledgementView(_WorkflowView):
    def post(self, request, hold_id):
        data = _valid(AcknowledgementBody, request)
        data["evidence_ids"] = [str(i) for i in data["evidence_ids"]]
        key = request.headers.get("Idempotency-Key", "")

        def handler():
            acknowledgement = workflow.acknowledge_hold(
                self.tenant_ctx, hold_id, submission_key=key, request_id=_rid(request), **data
            )
            return self.case_result(
                acknowledgement.hold.case_id,
                status.HTTP_201_CREATED,
                acknowledgement_id=str(acknowledgement.id),
            )

        return self.keyed(request, f"actions.acknowledge:{hold_id}", handler)


class CaseCloseView(_WorkflowView):
    def post(self, request, case_id):
        data = _valid(CloseBody, request)
        data["evidence_ids"] = [str(i) for i in data["evidence_ids"]]

        def handler():
            workflow.close_case(self.tenant_ctx, case_id, request_id=_rid(request), **data)
            return self.case_result(case_id)

        return self.keyed(request, f"cases.close:{case_id}", handler)


class CaseReopenView(_WorkflowView):
    def post(self, request, case_id):
        data = _valid(ReopenBody, request)

        def handler():
            workflow.reopen_case(self.tenant_ctx, case_id, request_id=_rid(request), **data)
            return self.case_result(case_id)

        return self.keyed(request, f"cases.reopen:{case_id}", handler)
