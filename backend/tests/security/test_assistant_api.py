"""Assistant prototype HTTP route: authentication, CSRF, scoping and guards (ADR-0003). Fake client only."""

from decimal import Decimal

import jsonschema
import pytest
from django.utils import timezone

from accounts.models import Membership, Tenant
from assistant import views
from assistant.client import OpenRouterClient
from assistant.controls import system_bucket
from assistant.models import AssistantRun, SpendLedger
from tests.assistant_fakes import FakeClient
from tests.conftest import csrf_token, signed_in
from tests.integration.test_assistant_core import QUESTION, citing_reply
from tests.openapi_spec import schema
from tests.t05 import ctx_for, exact_case, with_evidence

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def no_live_requests(monkeypatch):
    """Fail loudly if anything reaches the real client."""

    def refuse(self, payload):
        raise AssertionError("A live OpenRouter request was attempted in a test")

    monkeypatch.setattr(OpenRouterClient, "complete", refuse)


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient(reply=citing_reply)
    monkeypatch.setattr(views, "get_client", lambda: client)
    return client


@pytest.fixture
def ai_on(settings):
    settings.AI_ENABLED = True
    settings.APP_MODE = "demo"
    settings.AI_ASSISTANT_MODEL = "google/gemini-2.5-flash-lite"
    settings.AI_RUN_LIMIT_USD = "0.05"
    settings.AI_PRICE_SNAPSHOT = {
        "version": "synthetic-test-v1",
        "approved_at": "2020-01-01T00:00:00+00:00",
        "valid_until": "2100-01-01T00:00:00+00:00",
        "text_only_no_extra_fees": True,
        "routes": {"google/gemini-2.5-flash-lite": ["0.10", "0.40"], "openai/gpt-4.1-mini": ["0.40", "1.60"]},
    }
    settings.AI_MAX_CONCURRENT_RUNS = 2
    settings.AI_MAX_CONCURRENT_RUNS_PER_TENANT = 2
    return settings


@pytest.fixture
def world(tenant_a):
    world = exact_case(tenant_a)
    with_evidence(world)
    return world


def url(case_id) -> str:
    return f"/api/v1/cases/{case_id}/assistant/explain"


def ask(client, case_id, body=None, **headers):
    return client.post(
        url(case_id), body if body is not None else {"question": QUESTION}, format="json", **headers
    )


def assert_error(response, status_code, code=None):
    assert response.status_code == status_code, response.content
    jsonschema.validate(response.json(), schema("Error"))
    if code is not None:
        assert response.json()["error"]["code"] == code
    assert not AssistantRun.objects.exists()


def test_member_gets_a_validated_answer_matching_the_contract(api_client, world, ai_on, fake):
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    response = ask(api_client, world["case"].id)
    assert response.status_code == 200, response.content
    body = response.json()
    jsonschema.validate(body, schema("AssistantExplanation"))
    assert body["status"] == "answered" and body["read_only"] is True
    assert AssistantRun.objects.count() == 1 and len(fake.payloads) == 1


def test_unauthenticated_is_401(api_client, world, ai_on, fake):
    assert_error(ask(api_client, world["case"].id), 401)
    assert fake.payloads == []


def test_no_selected_workspace_is_403(api_client, world, ai_on, fake):
    signed_in(api_client, world["operator"].user)
    assert_error(ask(api_client, world["case"].id), 403, "TENANT_NOT_SELECTED")


def test_revoked_member_is_403(api_client, world, ai_on, fake):
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    Membership.objects.filter(pk=world["operator"].membership.pk).update(revoked_at=timezone.now())
    assert_error(ask(api_client, world["case"].id), 403, "NO_ACTIVE_MEMBERSHIP")
    assert fake.payloads == []


def test_missing_csrf_token_is_403_and_valid_token_is_accepted(csrf_client, world, ai_on, fake):
    signed_in(csrf_client, world["operator"].user, world["operator"].tenant)
    assert_error(ask(csrf_client, world["case"].id), 403)
    assert fake.payloads == []

    token = csrf_token(csrf_client)
    response = ask(csrf_client, world["case"].id, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 200, response.content


@pytest.mark.parametrize("case_id", ["other", "00000000-0000-0000-0000-000000000000", "not-a-uuid"])
def test_other_workspace_or_unknown_case_is_404(api_client, world, tenant_b, ai_on, fake, case_id):
    outsider = ctx_for(tenant_b, "reviewer@b.test", reviewer=True)
    signed_in(api_client, outsider.user, tenant_b)
    target = world["case"].id if case_id == "other" else case_id
    assert_error(ask(api_client, target), 404, "NOT_FOUND")
    assert fake.payloads == []


def test_live_workspace_is_503_demo_only(api_client, world, ai_on, fake):
    Tenant.objects.filter(pk=world["operator"].tenant.pk).update(mode=Tenant.Mode.LIVE)
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    response = ask(api_client, world["case"].id)
    assert_error(response, 503, "AI_DEMO_ONLY")
    assert response.json()["error"]["retryable"] is True
    assert fake.payloads == []


def test_non_demo_app_mode_is_503(api_client, world, ai_on, fake):
    ai_on.APP_MODE = "live"
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    assert_error(ask(api_client, world["case"].id), 503, "AI_DEMO_ONLY")


def test_ai_disabled_is_503(api_client, world, ai_on, fake):
    ai_on.AI_ENABLED = False
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    assert_error(ask(api_client, world["case"].id), 503, "AI_DISABLED")
    assert fake.payloads == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": ["a"]},
        {"q": QUESTION},
    ],
)
def test_invalid_question_is_400(api_client, world, ai_on, fake, body):
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    assert_error(ask(api_client, world["case"].id, body), 400)
    assert fake.payloads == []


def test_non_json_body_is_415(api_client, world, ai_on, fake):
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    response = api_client.post(url(world["case"].id), {"question": QUESTION})  # multipart form
    assert_error(response, 415)


def test_get_is_not_allowed(api_client, world, ai_on, fake):
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    assert_error(api_client.get(url(world["case"].id)), 405)


def test_spending_cap_is_429(api_client, world, ai_on, fake):
    SpendLedger.objects.create(name=system_bucket(), limit_usd=Decimal("0.001"))
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    response = ask(api_client, world["case"].id)
    assert_error(response, 429, "AI_BUDGET_EXCEEDED")
    assert response.json()["error"]["retryable"] is True
    assert fake.payloads == []
    assert SpendLedger.objects.get(name=system_bucket()).reserved_usd == 0


def test_per_run_cap_is_429(api_client, world, ai_on, fake):
    ai_on.AI_RUN_LIMIT_USD = "0.0001"
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    assert_error(ask(api_client, world["case"].id), 429, "AI_BUDGET_EXCEEDED")
    assert fake.payloads == []


def test_upstream_failure_is_503_without_details(api_client, world, ai_on, monkeypatch):
    client = FakeClient(error=("auth_failed", False))
    monkeypatch.setattr(views, "get_client", lambda: client)
    signed_in(api_client, world["operator"].user, world["operator"].tenant)
    response = api_client.post(url(world["case"].id), {"question": QUESTION}, format="json")
    assert response.status_code == 503
    jsonschema.validate(response.json(), schema("Error"))
    assert response.json()["error"]["code"] == "AI_AUTH_FAILED"
    assert "Bearer" not in response.content.decode()
    # The request was attempted, so its run is recorded as failed with nothing charged.
    assert AssistantRun.objects.get().status == AssistantRun.Status.FAILED
