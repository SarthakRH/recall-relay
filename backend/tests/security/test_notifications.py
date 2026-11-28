"""Focused security and workflow tests for in-app notifications (T14).

Covers:
- Recipient and tenant isolation
- Live membership recheck and revocation access denial
- Transactional rollback on workflow failures
- Deduplication of repeated deliveries
- Bounded cursor pagination and unread filtering
- Mark single and mark-all as read state
- Clear distinction between notification unread state and outstanding task state
- Safe payloads without evidence text, questions, or secrets
"""

import pytest
from django.utils import timezone

from cases.workflow import WorkflowConflict, reply_to_task, request_evidence
from notifications.models import Notification
from notifications.services import create_notification, serialize_notification
from tests.conftest import make_member, signed_in
from tests.t05 import exact_case, refreshed

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(tenant_a):
    return exact_case(tenant_a, verified=True)


def as_member(client, user, tenant, mfa=True):
    signed_in(client, user, tenant, mfa=mfa)
    return client


def test_request_evidence_creates_notification_for_assignee_transactionally(world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    task = request_evidence(
        reviewer,
        case.id,
        question="Verify label serial number",
        requested_fields=["serial"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )

    notif = Notification.objects.filter(recipient=operator.user).first()
    assert notif is not None
    assert notif.tenant_id == tenant_a.id
    assert notif.recipient_id == operator.user.pk
    assert notif.actor_id == reviewer.user.pk
    assert notif.action == Notification.Action.TASK_ASSIGNED
    assert notif.case_id == case.id
    assert notif.task_id == task.id
    assert notif.read_at is None
    assert notif.is_read is False

    # Safe payload: no evidence or question text fields on notification model
    assert not hasattr(notif, "question")
    assert not hasattr(notif, "text")


def test_reply_to_task_creates_notification_for_creator_transactionally(world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    task = request_evidence(
        reviewer,
        case.id,
        question="Verify label serial number",
        requested_fields=["serial"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )

    case = refreshed(case)
    evidence = reply_to_task(
        operator,
        task.id,
        text="Serial number is 22A-0098.",
        expected_version=case.version,
    )
    assert evidence is not None

    reply_notif = Notification.objects.filter(
        recipient=reviewer.user, action=Notification.Action.TASK_ANSWERED
    ).first()
    assert reply_notif is not None
    assert reply_notif.tenant_id == tenant_a.id
    assert reply_notif.actor_id == operator.user.pk
    assert reply_notif.case_id == case.id
    assert reply_notif.task_id == task.id
    assert reply_notif.read_at is None


def test_transactional_rollback_creates_no_notification(world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    initial_count = Notification.objects.count()

    # Wrong version raises WorkflowConflict inside the atomic block
    with pytest.raises(WorkflowConflict):
        request_evidence(
            reviewer,
            case.id,
            question="Verify label serial number",
            requested_fields=["serial"],
            assignee_id=operator.user.pk,
            expected_version=case.version + 999,
        )

    # Rolled back with transaction
    assert Notification.objects.count() == initial_count


def test_deduplication_repeated_action_creates_no_duplicate(world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    task = request_evidence(
        reviewer,
        case.id,
        question="Verify label serial number",
        requested_fields=["serial"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )

    assert Notification.objects.filter(recipient=operator.user).count() == 1

    # Simulate duplicate delivery with same dedupe_key
    n2 = create_notification(
        tenant=tenant_a,
        recipient=operator.user,
        actor=reviewer.user,
        action=Notification.Action.TASK_ASSIGNED,
        case=case,
        task=task,
    )

    assert Notification.objects.filter(recipient=operator.user).count() == 1
    assert n2.id == Notification.objects.filter(recipient=operator.user).first().id


def test_recipient_isolation_within_same_tenant(api_client, world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    other_op, _ = make_member(tenant_a, "other_op@a.test", operator=True)
    case = refreshed(world["case"])

    request_evidence(
        reviewer,
        case.id,
        question="Check model",
        requested_fields=["model"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )
    notif = Notification.objects.filter(recipient=operator.user).first()
    assert notif is not None

    # other_op logs in and cannot see operator's notification
    as_member(api_client, other_op, tenant_a)

    list_res = api_client.get("/api/v1/notifications")
    assert list_res.status_code == 200
    assert list_res.json()["results"] == []
    assert list_res.json()["unread_count"] == 0

    count_res = api_client.get("/api/v1/notifications/unread-count")
    assert count_res.status_code == 200
    assert count_res.json()["unread_count"] == 0

    # other_op cannot mark operator's notification as read
    read_res = api_client.post(f"/api/v1/notifications/{notif.id}/read")
    assert read_res.status_code == 404


def test_tenant_isolation_cross_tenant(api_client, world, tenant_a, tenant_b):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    request_evidence(
        reviewer,
        case.id,
        question="Check model",
        requested_fields=["model"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )
    notif = Notification.objects.filter(recipient=operator.user).first()

    # User in tenant_b cannot access tenant_a's notifications
    user_b, _ = make_member(tenant_b, "user@b.test", operator=True)
    as_member(api_client, user_b, tenant_b)

    list_res = api_client.get("/api/v1/notifications")
    assert list_res.status_code == 200
    assert list_res.json()["results"] == []

    read_res = api_client.post(f"/api/v1/notifications/{notif.id}/read")
    assert read_res.status_code == 404


def test_revocation_denies_notification_access(api_client, world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    request_evidence(
        reviewer,
        case.id,
        question="Check model",
        requested_fields=["model"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )
    notif = Notification.objects.filter(recipient=operator.user).first()
    assert notif is not None

    as_member(api_client, operator.user, tenant_a)

    # Active member can see it
    res = api_client.get("/api/v1/notifications")
    assert res.status_code == 200
    assert len(res.json()["results"]) == 1

    # Revoke operator's membership
    operator.membership.revoked_at = timezone.now()
    operator.membership.save(update_fields=["revoked_at"])

    # Revoked member is immediately denied (403 no_active_membership)
    assert api_client.get("/api/v1/notifications").status_code == 403
    assert api_client.get("/api/v1/notifications/unread-count").status_code == 403
    assert api_client.post(f"/api/v1/notifications/{notif.id}/read").status_code == 403
    assert api_client.post("/api/v1/notifications/mark-all-read").status_code == 403


def test_pagination_and_unread_filtering(api_client, world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    # Create 4 notifications
    for i in range(4):
        create_notification(
            tenant=tenant_a,
            recipient=operator.user,
            actor=reviewer.user,
            action=Notification.Action.TASK_ASSIGNED,
            case=case,
            dedupe_key=f"test-dedupe-{i}",
        )

    as_member(api_client, operator.user, tenant_a)

    # Bounded page size = 2
    page1 = api_client.get("/api/v1/notifications?limit=2")
    assert page1.status_code == 200
    data1 = page1.json()
    assert len(data1["results"]) == 2
    assert data1["has_more"] is True
    assert data1["next_cursor"] is not None
    assert data1["unread_count"] == 4

    # Fetch page 2 with cursor
    cursor = data1["next_cursor"]
    page2 = api_client.get(f"/api/v1/notifications?limit=2&cursor={cursor}")
    assert page2.status_code == 200
    data2 = page2.json()
    assert len(data2["results"]) == 2
    assert data2["has_more"] is False
    assert data2["next_cursor"] is None

    # Mark first notification as read
    first_id = data1["results"][0]["id"]
    api_client.post(f"/api/v1/notifications/{first_id}/read")

    # Unread filtering
    unread_res = api_client.get("/api/v1/notifications?unread_only=true")
    assert unread_res.status_code == 200
    unread_data = unread_res.json()
    assert len(unread_data["results"]) == 3
    assert unread_data["unread_count"] == 3
    assert all(r["is_read"] is False for r in unread_data["results"])


def test_mark_single_and_mark_all_read(api_client, world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    notifs = [
        create_notification(
            tenant=tenant_a,
            recipient=operator.user,
            actor=reviewer.user,
            action=Notification.Action.TASK_ASSIGNED,
            case=case,
            dedupe_key=f"mark-test-{i}",
        )
        for i in range(3)
    ]

    as_member(api_client, operator.user, tenant_a)

    count_res = api_client.get("/api/v1/notifications/unread-count")
    assert count_res.json()["unread_count"] == 3

    # Mark single notification as read
    read_res = api_client.post(f"/api/v1/notifications/{notifs[0].id}/read")
    assert read_res.status_code == 200
    assert read_res.json()["is_read"] is True
    assert read_res.json()["read_at"] is not None

    count_res = api_client.get("/api/v1/notifications/unread-count")
    assert count_res.json()["unread_count"] == 2

    # Mark all as read
    all_res = api_client.post("/api/v1/notifications/mark-all-read")
    assert all_res.status_code == 200
    assert all_res.json()["marked_read"] == 2
    assert all_res.json()["unread_count"] == 0

    count_res = api_client.get("/api/v1/notifications/unread-count")
    assert count_res.json()["unread_count"] == 0


def test_distinguish_unread_notification_from_outstanding_task(api_client, world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    task = request_evidence(
        reviewer,
        case.id,
        question="Check model",
        requested_fields=["model"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )
    notif = Notification.objects.filter(recipient=operator.user).first()

    as_member(api_client, operator.user, tenant_a)

    # 1. Initially: Notification is UNREAD, Task is OUTSTANDING (open)
    res = api_client.get("/api/v1/notifications")
    item = res.json()["results"][0]
    assert item["is_read"] is False
    assert item["task_status"] == "open"
    assert item["is_task_outstanding"] is True

    # 2. Mark notification as read: Notification is READ, but Task remains OUTSTANDING
    api_client.post(f"/api/v1/notifications/{notif.id}/read")
    res = api_client.get("/api/v1/notifications")
    item = res.json()["results"][0]
    assert item["is_read"] is True
    assert item["task_status"] == "open"
    assert item["is_task_outstanding"] is True  # Task is still open!

    # 3. Answer task: Task is now ANSWERED, no longer outstanding
    case = refreshed(case)
    reply_to_task(operator, task.id, text="Answered", expected_version=case.version)

    res = api_client.get("/api/v1/notifications")
    # Find the task_assigned notification again
    assigned_item = next(r for r in res.json()["results"] if r["id"] == str(notif.id))
    assert assigned_item["is_read"] is True
    assert assigned_item["task_status"] == "answered"
    assert assigned_item["is_task_outstanding"] is False


def test_safe_payload_contains_no_sensitive_or_evidence_text(world, tenant_a):
    operator = world["operator"]
    reviewer = world["reviewer"]
    case = refreshed(world["case"])

    request_evidence(
        reviewer,
        case.id,
        question="Secret sensitive question with proprietary text",
        requested_fields=["serial"],
        assignee_id=operator.user.pk,
        expected_version=case.version,
    )
    notif = Notification.objects.filter(recipient=operator.user).first()
    serialized = serialize_notification(notif)

    # Verify no question or evidence content leaked into serialized dictionary
    serialized_values = str(serialized).lower()
    assert "secret sensitive question" not in serialized_values
    assert "proprietary" not in serialized_values
