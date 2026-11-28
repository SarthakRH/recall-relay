"""T05 over HTTP: idempotent retry after a lost response, CSRF, roles and tenant isolation."""

from datetime import timedelta

import jsonschema
import pytest
from django.utils import timezone

from audit.models import AuditEvent
from cases.models import Acknowledgement, Approval, Hold
from tests.conftest import csrf_token, signed_in
from tests.openapi_spec import schema
from tests.t05 import ctx_for, exact_case, pending_proposal, refreshed

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(tenant_a):
    return exact_case(tenant_a, verified=True)


def as_member(client, ctx, tenant):
    signed_in(client, ctx.user, tenant, mfa=True)
    return client


def decide(client, proposal, version, key, decision="approve"):
    return client.post(
        f"/api/v1/proposals/{proposal.id}/decision",
        {
            "decision": decision,
            "expected_version": version,
            "proposal_digest": proposal.digest,
            "reason": "Reviewed",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


def test_retry_after_timeout_replays_instead_of_duplicating(api_client, world, tenant_a):
    proposal, _ = pending_proposal(world)
    version = refreshed(world["case"]).version
    as_member(api_client, world["reviewer"], tenant_a)

    first = decide(api_client, proposal, version, key="decision-key-0001")
    # The client never saw `first` (timeout) and retries with the same key and body.
    retry = decide(api_client, proposal, version, key="decision-key-0001")

    assert first.status_code == retry.status_code == 200
    assert retry["Idempotent-Replayed"] == "true"
    assert retry.json() == first.json()
    assert first.json()["application_action_status"] == "committed"
    assert first.json()["physical_acknowledgement_status"] == "pending"
    assert Hold.objects.count() == 1 and Approval.objects.count() == 1
    assert AuditEvent.objects.filter(action="hold.recorded").count() == 1

    different_key = decide(api_client, proposal, version, key="decision-key-0002")
    assert different_key.status_code == 409
    assert different_key.json()["error"]["code"] == "PROPOSAL_NOT_PENDING"
    assert Hold.objects.count() == 1


def test_acknowledgement_retry_is_single(api_client, world, tenant_a):
    proposal, _ = pending_proposal(world)
    reviewer = as_member(api_client, world["reviewer"], tenant_a)
    hold_id = decide(reviewer, proposal, refreshed(world["case"]).version, "decision-key-0003").json()[
        "hold_id"
    ]
    as_member(api_client, world["operator"], tenant_a)
    body = {
        "text": "Moved 4 units to cage Q1.",
        "occurred_at": (timezone.now() - timedelta(minutes=3)).isoformat(),
    }

    responses = [
        api_client.post(
            f"/api/v1/actions/{hold_id}/acknowledgements",
            body,
            format="json",
            HTTP_IDEMPOTENCY_KEY="ack-key-000001",
        )
        for _ in range(2)
    ]

    assert [r.status_code for r in responses] == [201, 201]
    assert responses[1]["Idempotent-Replayed"] == "true"
    assert Acknowledgement.objects.count() == 1
    detail = responses[0].json()["case"]
    jsonschema.validate(detail, schema("CaseDetail"))
    assert detail["hold"]["physical_action"] == "acknowledged"


def test_case_detail_distinguishes_proposed_recorded_and_acknowledged(api_client, world, tenant_a):
    proposal, _ = pending_proposal(world)
    as_member(api_client, world["reviewer"], tenant_a)
    case_url = f"/api/v1/cases/{world['case'].id}"

    proposed = api_client.get(case_url).json()
    assert proposed["hold"] is None
    assert proposed["proposals"][0]["status"] == "pending_review"
    assert "decide_proposal" in proposed["available_actions"]

    decided = decide(api_client, proposal, proposed["version"], "decision-key-0004").json()["case"]
    jsonschema.validate(decided, schema("CaseDetail"))
    assert decided["status"] == "action_pending_ack"
    assert decided["hold"]["application_record"] == "recorded"
    assert decided["hold"]["physical_action"] == "not_confirmed"
    assert decided["hold"]["acknowledged_at"] is None
    assert "acknowledge" not in decided["available_actions"]  # Reviewer is not the assigned operator.


def test_mutations_need_csrf_and_idempotency_keys(csrf_client, world, tenant_a):
    as_member(csrf_client, world["operator"], tenant_a)
    case = refreshed(world["case"])
    url = f"/api/v1/cases/{case.id}/evidence"
    body = {"expected_version": case.version, "text": "Label read", "origin": "stock_check"}

    assert (
        csrf_client.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="evidence-key-01").status_code == 403
    )
    token = csrf_token(csrf_client)
    no_key = csrf_client.post(url, body, format="json", HTTP_X_CSRFTOKEN=token)
    assert no_key.status_code == 400 and no_key.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    ok = csrf_client.post(
        url, body, format="json", HTTP_X_CSRFTOKEN=token, HTTP_IDEMPOTENCY_KEY="evidence-key-01"
    )
    assert ok.status_code == 201


def test_roles_are_enforced_over_http(api_client, world, tenant_a):
    proposal, evidence = pending_proposal(world)
    case = refreshed(world["case"])
    operator = as_member(api_client, world["operator"], tenant_a)

    draft = operator.post(
        f"/api/v1/cases/{case.id}/proposals",
        {
            "expected_version": case.version,
            "type": "internal_hold",
            "reason": "x",
            "quantity": 1,
            "assignee_id": str(world["operator"].user.pk),
            "evidence_ids": [str(evidence.id)],
        },
        format="json",
    )
    assert draft.status_code == 403 and draft.json()["error"]["code"] == "ROLE_REQUIRED"
    assert decide(operator, proposal, case.version, "operator-decides-1").status_code == 403
    close = operator.post(
        f"/api/v1/cases/{case.id}/close",
        {"expected_version": case.version, "resolution": "not_applicable", "reason": "x"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="operator-closes-1",
    )
    assert close.status_code == 403
    assert Hold.objects.count() == 0


def test_other_workspace_cannot_touch_any_t05_record(api_client, world, tenant_a, tenant_b):
    proposal, evidence = pending_proposal(world)
    reviewer_a = as_member(api_client, world["reviewer"], tenant_a)
    hold_id = decide(reviewer_a, proposal, refreshed(world["case"]).version, "decision-key-0005").json()[
        "hold_id"
    ]
    task_ctx = world["reviewer"]
    from cases.workflow import request_evidence

    task = request_evidence(
        task_ctx,
        world["case"].id,
        question="q",
        requested_fields=["model"],
        assignee_id=world["operator"].user.pk,
        expected_version=refreshed(world["case"]).version,
    )
    outsider = ctx_for(tenant_b, "all-roles@b.test", operator=True, reviewer=True, owner=True)
    client = as_member(api_client, outsider, tenant_b)
    case_id = world["case"].id
    key = {"HTTP_IDEMPOTENCY_KEY": "outsider-key-01"}

    attempts = [
        client.get(f"/api/v1/cases/{case_id}"),
        client.post(
            f"/api/v1/cases/{case_id}/evidence",
            {"expected_version": 1, "text": "x", "origin": "stock_check"},
            format="json",
            **key,
        ),
        client.post(
            f"/api/v1/cases/{case_id}/tasks",
            {
                "expected_version": 1,
                "question": "q",
                "requested_fields": ["model"],
                "assignee_id": str(outsider.user.pk),
            },
            format="json",
            **key,
        ),
        client.post(
            f"/api/v1/tasks/{task.id}/reply", {"expected_version": 1, "text": "x"}, format="json", **key
        ),
        client.post(
            f"/api/v1/proposals/{proposal.id}/decision",
            {"decision": "reject", "expected_version": 1, "proposal_digest": proposal.digest, "reason": "x"},
            format="json",
            **key,
        ),
        client.post(
            f"/api/v1/actions/{hold_id}/acknowledgements",
            {"text": "x", "occurred_at": timezone.now().isoformat()},
            format="json",
            **key,
        ),
        client.post(
            f"/api/v1/cases/{case_id}/close",
            {"expected_version": 1, "resolution": "not_applicable", "reason": "x"},
            format="json",
            **key,
        ),
    ]

    assert [r.status_code for r in attempts] == [404] * len(attempts)
    assert client.get("/api/v1/tasks").json()["results"] == []
    assert "H7131" not in "".join(r.content.decode() for r in attempts)


def test_my_tasks_lists_only_the_callers_tasks(api_client, world, tenant_a):
    from cases.workflow import request_evidence

    case = refreshed(world["case"])
    request_evidence(
        world["reviewer"],
        case.id,
        question="Transcribe the label",
        requested_fields=["model"],
        assignee_id=world["operator"].user.pk,
        expected_version=case.version,
    )

    mine = as_member(api_client, world["operator"], tenant_a).get("/api/v1/tasks").json()["results"]
    assert [t["question"] for t in mine] == ["Transcribe the label"]
    theirs = as_member(api_client, world["reviewer"], tenant_a).get("/api/v1/tasks").json()["results"]
    assert theirs == []
