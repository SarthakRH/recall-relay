import pytest
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from accounts.models import Membership
from accounts.services import revoke_membership
from common.scoping import TenantContext, resolve_tenant_context
from tests.conftest import make_member, signed_in

pytestmark = pytest.mark.django_db


def context_for(user, membership, verified=False):
    if verified:
        user.is_verified = lambda: True
    return TenantContext(user=user, tenant=membership.tenant, membership=membership)


# --- Roles -------------------------------------------------------------------------------------------


def test_operator_cannot_list_members(api_client, operator_a, tenant_a):
    user, _ = operator_a
    signed_in(api_client, user, tenant_a)
    response = api_client.get("/api/v1/members")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ROLE_REQUIRED"


def test_reviewer_is_not_implicitly_owner(api_client, tenant_a):
    user, _ = make_member(tenant_a, "reviewer@a.test", reviewer=True)
    signed_in(api_client, user, tenant_a)

    assert api_client.get("/api/v1/members").status_code == 403


def test_owner_can_list_and_read_members(api_client, owner_a, operator_a, tenant_a):
    user, _ = owner_a
    _, operator_membership = operator_a
    signed_in(api_client, user, tenant_a, mfa=True)

    assert api_client.get("/api/v1/members").status_code == 200
    detail = api_client.get(f"/api/v1/members/{operator_membership.id}")
    assert detail.status_code == 200
    assert detail.json()["roles"] == ["operator"]


def test_owner_in_other_tenant_has_no_authority_here(api_client, owner_b, tenant_a, operator_a):
    """Owner status is per tenant: an owner of B cannot act in A even with A selected."""
    user, _ = owner_b
    signed_in(api_client, user, tenant_a, mfa=True)

    assert api_client.get("/api/v1/members").status_code == 403


def test_operator_cannot_revoke_membership_at_service_boundary(operator_a, owner_a):
    user, membership = operator_a
    _, owner_membership = owner_a

    with pytest.raises(PermissionDenied):
        revoke_membership(context_for(user, membership), owner_membership.id)
    owner_membership.refresh_from_db()
    assert owner_membership.revoked_at is None


def test_owner_cannot_revoke_membership_in_another_tenant(owner_a, owner_b):
    user, membership = owner_a
    _, foreign = owner_b

    with pytest.raises(NotFound):
        revoke_membership(context_for(user, membership, verified=True), foreign.id)
    foreign.refresh_from_db()
    assert foreign.revoked_at is None


def test_owner_cannot_revoke_self(owner_a):
    user, membership = owner_a

    with pytest.raises(PermissionDenied):
        revoke_membership(context_for(user, membership, verified=True), membership.id)


def test_owner_revokes_member_and_revocation_is_recorded(owner_a, operator_a):
    owner, owner_membership = owner_a
    _, target = operator_a

    revoke_membership(context_for(owner, owner_membership, verified=True), target.id)

    target.refresh_from_db()
    assert target.revoked_at is not None
    assert target.revoked_by == owner
    assert Membership.objects.filter(pk=target.pk).exists()  # Recorded, not deleted.


def test_membership_requires_at_least_one_role(tenant_a):
    from django.db import IntegrityError, transaction

    from accounts.models import User

    user = User.objects.create_user("norole@a.test")
    with pytest.raises(IntegrityError), transaction.atomic():
        Membership.objects.create(tenant=tenant_a, user=user)


# --- Revocation takes effect on the next request -------------------------------------------------------


def test_revoked_membership_blocks_existing_session(api_client, owner_a, operator_a, tenant_a):
    owner, owner_membership = owner_a
    operator, operator_membership = operator_a
    signed_in(api_client, operator, tenant_a)
    assert api_client.get("/api/v1/tenant").status_code == 200

    revoke_membership(context_for(owner, owner_membership, verified=True), operator_membership.id)

    response = api_client.get("/api/v1/tenant")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "NO_ACTIVE_MEMBERSHIP"
    me = api_client.get("/api/v1/auth/me").json()
    assert me["memberships"] == []
    assert me["selected_tenant_id"] is None


def test_revoked_member_cannot_reselect_tenant(api_client, operator_a, tenant_a):
    user, membership = operator_a
    membership.revoked_at = timezone.now()
    membership.save()
    signed_in(api_client, user)

    response = api_client.post("/api/v1/auth/select-tenant", {"tenant_id": str(tenant_a.id)}, format="json")
    assert response.status_code == 404


def test_revoked_owner_loses_owner_endpoints(api_client, owner_a, tenant_a):
    user, membership = owner_a
    signed_in(api_client, user, tenant_a, mfa=True)
    membership.revoked_at = timezone.now()
    membership.save()

    assert api_client.get("/api/v1/members").status_code == 403


def test_deactivated_user_session_is_treated_as_unauthenticated(api_client, owner_a, tenant_a):
    user, _ = owner_a
    signed_in(api_client, user, tenant_a)
    user.is_active = False
    user.save()

    assert api_client.get("/api/v1/tenant").status_code == 401


def test_resolve_tenant_context_rechecks_membership_each_call(rf, operator_a, tenant_a):
    from django.contrib.sessions.backends.db import SessionStore

    user, membership = operator_a
    request = rf.get("/")
    request.user = user
    request.session = SessionStore()
    request.session["selected_tenant_id"] = str(tenant_a.id)
    assert resolve_tenant_context(request).tenant == tenant_a

    Membership.objects.filter(pk=membership.pk).update(revoked_at=timezone.now())

    with pytest.raises(PermissionDenied):
        resolve_tenant_context(request)


def test_unverified_reviewer_cannot_request_evidence_creates_neither_task_nor_audit(
    tenant_a, operator_a
):
    from audit.models import AuditEvent
    from cases.models import EvidenceTask
    from cases.workflow import request_evidence
    from tests.t05 import exact_case

    reviewer_user, reviewer_membership = make_member(tenant_a, "reviewer_unverified@a.test", reviewer=True)
    unverified_ctx = context_for(reviewer_user, reviewer_membership, verified=False)
    case_bundle = exact_case(tenant_a, verified=True)
    case = case_bundle["case"]

    initial_task_count = EvidenceTask.objects.count()
    initial_audit_count = AuditEvent.objects.count()

    with pytest.raises(PermissionDenied) as exc_info:
        request_evidence(
            unverified_ctx,
            case.id,
            question="Unverified reviewer evidence request",
            requested_fields=["model"],
            assignee_id=operator_a[0].pk,
            expected_version=case.version,
        )

    assert exc_info.value.get_codes() == "mfa_required"
    assert EvidenceTask.objects.count() == initial_task_count
    assert AuditEvent.objects.count() == initial_audit_count
