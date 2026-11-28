"""T11 accounting and request-control tests. Only fake providers/receipts; real disposable PostgreSQL."""

import copy
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO

import httpx
import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from assistant.client import ModelRequestError, OpenRouterClient, build_payload, parse_response
from assistant.context import build_context
from assistant.controls import (
    AssistantBudgetExceeded,
    AssistantUnavailable,
    claim_transport,
    create_run,
    dispatch_request,
    execute_request,
    reconcile_usage,
    reserve_request,
    route_policy,
    settle_request,
)
from assistant.models import AIRequest, AssistantRun, RouteControl, SpendLedger
from assistant.services import SCHEMA_TOKENS, explain_case
from assistant.validation import ANSWER_SCHEMA
from tests.assistant_fakes import FakeClient
from tests.integration.test_assistant_core import QUESTION, ai_on, citing_reply  # noqa: F401
from tests.t05 import exact_case, with_evidence

MODEL = "google/gemini-2.5-flash-lite"
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def prepared(tenant_a, ai_on):  # noqa: F811
    world = exact_case(tenant_a)
    with_evidence(world)
    context = build_context(world["case"], QUESTION, schema_tokens=SCHEMA_TOKENS)
    return world, context


def start(prepared):
    world, context = prepared
    run = create_run(world["operator"], world["case"], QUESTION, context, MODEL)
    return run, run.requests.get()


def payload_for(prepared):
    return build_payload(prepared[1].messages, ANSWER_SCHEMA, model=MODEL)


def balances(request):
    return list(request.ledgers.order_by("rank").values_list("spent_usd", "reserved_usd"))


@pytest.mark.parametrize("rank", range(4))
def test_every_hierarchy_cap_refuses_without_partial_writes(prepared, rank):
    world, context = prepared
    run, request = start(prepared)
    settle_request(request.pk, cost=Decimal(0))
    ledger = request.ledgers.get(rank=rank)
    ledger.limit_usd = Decimal("0.000001")
    ledger.save()
    before = list(SpendLedger.objects.order_by("name").values())
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)
    run.refresh_from_db()
    assert run.attempts == 1 and run.requests.count() == 1
    assert list(SpendLedger.objects.order_by("name").values()) == before


def test_unknown_reserves_all_buckets_until_receipt_even_without_generation(prepared):
    run, request = start(prepared)
    settle_request(request.pk, cost=None, error_code="timeout_after_dispatch")
    assert balances(request) == [(0, request.reserved_usd)] * 4
    reconcile_usage(request.pk, receipt_id="synthetic-statement-line-1", cost=Decimal("0.000123"))
    assert balances(request) == [(Decimal("0.000123"), 0)] * 4
    run.refresh_from_db()
    assert run.cost_usd == Decimal("0.000123")


def test_reconcile_twenty_times_concurrently_books_once(prepared):
    _, request = start(prepared)
    settle_request(request.pk, cost=None)
    barrier = threading.Barrier(20)
    outcomes = []

    def race():
        try:
            barrier.wait(timeout=15)
            reconcile_usage(request.pk, receipt_id="synthetic-receipt-race", cost=Decimal("0.0001"))
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            connection.close()

    threads = [threading.Thread(target=race) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert outcomes == ["ok"] * 20
    assert balances(request) == [(Decimal("0.0001"), 0)] * 4


def test_receipt_cannot_settle_two_requests_or_change_settled_cost(prepared):
    world, context = prepared
    run, first = start(prepared)
    reconcile_usage(first.pk, receipt_id="synthetic-unique-line", cost=Decimal("0.0001"))
    second = reserve_request(
        world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound
    )
    with pytest.raises(AssistantUnavailable):
        reconcile_usage(second.pk, receipt_id="synthetic-unique-line", cost=Decimal("0.0001"))
    with pytest.raises(AssistantUnavailable):
        reconcile_usage(first.pk, receipt_id="synthetic-unique-line", cost=Decimal("0.0002"))
    second.refresh_from_db()
    assert second.cost_usd is None and second.state == "reserved"
    assert balances(second) == [(Decimal("0.0001"), second.reserved_usd)] * 4


def test_overrun_books_full_cost_and_blocks_all_future_ai(prepared):
    world, context = prepared
    run, request = start(prepared)
    cost = request.reserved_usd + Decimal("0.01")
    reconcile_usage(request.pk, receipt_id="synthetic-overrun", cost=cost)
    request.refresh_from_db()
    assert request.overrun_usd == Decimal("0.01")
    assert balances(request) == [(cost, 0)] * 4
    assert request.ledgers.filter(blocked=True).count() == 4
    assert RouteControl.objects.get(model="__system__").disabled
    with pytest.raises(AssistantUnavailable):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)


def test_five_attempts_survive_reload_unknowns_and_fallback(prepared):
    world, context = prepared
    run, first = start(prepared)
    settle_request(first.pk, cost=None)
    for attempt in range(2, 6):
        run = AssistantRun.objects.get(pk=run.pk)
        request = reserve_request(
            world["operator"],
            run.pk,
            model="openai/gpt-4.1-mini" if attempt == 5 else MODEL,
            purpose="fallback" if attempt == 5 else "continuation",
            input_token_bound=context.input_token_bound,
        )
        assert request.attempt == attempt
        settle_request(request.pk, cost=Decimal(0))
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)
    assert AIRequest.objects.filter(run=run).count() == 5
    assert request.ledgers.get(rank=3).reserved_usd == first.reserved_usd


def test_unknown_reservation_still_counts_against_run_cap(prepared, settings):
    world, context = prepared
    run, request = start(prepared)
    settle_request(request.pk, cost=None)
    settings.AI_RUN_LIMIT_USD = str(request.reserved_usd)
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)


def test_deadline_expiry_refuses_continuation(prepared):
    world, context = prepared
    run, request = start(prepared)
    settle_request(request.pk, cost=Decimal(0))
    AssistantRun.objects.filter(pk=run.pk).update(deadline_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)


def test_slots_free_on_unknown_but_spend_does_not(prepared, settings):
    settings.AI_MAX_CONCURRENT_RUNS_PER_TENANT = 1
    _, first = start(prepared)
    with pytest.raises(AssistantBudgetExceeded):
        start(prepared)
    settle_request(first.pk, cost=None)
    _, second = start(prepared)
    assert second.pk != first.pk
    assert first.ledgers.get(rank=0).reserved_usd == first.reserved_usd + second.reserved_usd


def test_system_slots_cover_different_tenants(prepared, tenant_b, settings):
    settings.AI_MAX_CONCURRENT_RUNS = 1
    start(prepared)
    other = exact_case(tenant_b)
    context = build_context(other["case"], QUESTION, schema_tokens=SCHEMA_TOKENS)
    with pytest.raises(AssistantBudgetExceeded):
        create_run(other["operator"], other["case"], QUESTION, context, MODEL)
    assert AssistantRun.objects.count() == 1


def test_utc_rollover_receipt_changes_original_buckets_only(prepared, monkeypatch):
    jan = datetime(2026, 1, 31, 23, 59, 55, tzinfo=UTC)
    monkeypatch.setattr("assistant.controls.timezone.now", lambda: jan)
    world, context = prepared
    run, first = start(prepared)
    settle_request(first.pk, cost=None)
    feb = jan + timedelta(seconds=10)
    monkeypatch.setattr("assistant.controls.timezone.now", lambda: feb)
    second = reserve_request(
        world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound
    )
    reconcile_usage(first.pk, receipt_id="synthetic-january", cost=Decimal("0.0001"))
    assert SpendLedger.objects.get(name="system:2026-01").reserved_usd == 0
    assert SpendLedger.objects.get(name="system:2026-02").reserved_usd == second.reserved_usd
    assert first.ledgers.get(rank=3).reserved_usd == second.reserved_usd


@pytest.mark.parametrize("mutation", ["missing", "expired", "future", "price", "fees", "unknown"])
def test_price_snapshot_fail_closed(prepared, settings, mutation):
    snapshot = copy.deepcopy(settings.AI_PRICE_SNAPSHOT)
    if mutation == "missing":
        snapshot = {}
    elif mutation == "expired":
        snapshot["valid_until"] = "2020-01-02T00:00:00+00:00"
    elif mutation == "future":
        snapshot["approved_at"] = "2099-01-01T00:00:00+00:00"
    elif mutation == "price":
        snapshot["routes"][MODEL][0] = "999"
    elif mutation == "fees":
        snapshot["text_only_no_extra_fees"] = False
    else:
        snapshot["routes"] = {}
    settings.AI_PRICE_SNAPSHOT = snapshot
    with pytest.raises(AssistantUnavailable):
        start(prepared)
    assert not AssistantRun.objects.exists()


def test_disabled_and_allowlist_apply_to_direct_shared_gate(prepared, settings):
    settings.AI_ENABLED = False
    with pytest.raises(AssistantUnavailable):
        start(prepared)
    with pytest.raises(AssistantUnavailable):
        route_policy("openrouter/auto")
    assert not AssistantRun.objects.exists()


def test_permissions_rechecked_before_dispatch(prepared):
    world, _ = prepared
    _, request = start(prepared)
    world["operator"].membership.revoked_at = timezone.now()
    world["operator"].membership.save()
    fake = FakeClient(reply=citing_reply)
    with pytest.raises(PermissionDenied):
        execute_request(world["operator"], request.pk, payload=payload_for(prepared), client=fake)
    request.refresh_from_db()
    assert request.cost_usd == 0 and request.state == "settled"
    assert not fake.payloads


@pytest.mark.parametrize("mutation", ["model", "tools", "fallback", "tokens", "content"])
def test_tampered_payload_cannot_consume_reservation(prepared, mutation):
    world, _ = prepared
    _, request = start(prepared)
    payload = payload_for(prepared)
    if mutation == "model":
        payload["model"] = "openrouter/auto"
    elif mutation == "tools":
        payload["tools"] = []
    elif mutation == "fallback":
        payload["provider"]["allow_fallbacks"] = True
    elif mutation == "tokens":
        payload["max_tokens"] = 99999
    else:
        payload["messages"][1]["content"] += "x" * 8192
    fake = FakeClient(reply=citing_reply)
    with pytest.raises(AssistantUnavailable):
        execute_request(world["operator"], request.pk, payload=payload, client=fake)
    assert not fake.payloads and balances(request) == [(0, 0)] * 4


def test_public_client_requires_reservation():
    with pytest.raises(ModelRequestError, match="reservation_required"):
        OpenRouterClient(api_key="synthetic", base_url="https://openrouter.test").complete({})


def test_transport_claim_is_bound_and_one_shot(prepared):
    world, _ = prepared
    _, request = start(prepared)
    payload = payload_for(prepared)
    dispatch_request(world["operator"], request.pk, payload=payload)
    claim_transport(request.pk, payload)
    with pytest.raises(AssistantUnavailable):
        claim_transport(request.pk, payload)
    with pytest.raises(AssistantUnavailable):
        execute_request(world["operator"], request.pk, payload=payload, client=FakeClient())
    request.refresh_from_db()
    assert request.state == "sending" and request.cost_usd is None


def test_mock_http_uses_shared_controls_and_records_usage(prepared):
    world, _ = prepared
    calls = []

    def handler(request):
        assert not connection.in_atomic_block
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "id": "synthetic-http-generation",
                "model": MODEL,
                "provider": "synthetic-provider",
                "choices": [
                    {
                        "message": {
                            "content": '{"assessment":"insufficient_evidence",'
                            '"summary":"Need evidence.","missing_fields":[],"citations":[]}'
                        }
                    }
                ],
                "usage": {
                    "cost": "0.0001",
                    "prompt_tokens": 100,
                    "completion_tokens": 10,
                    "completion_tokens_details": {"reasoning_tokens": 3},
                    "prompt_tokens_details": {"cached_tokens": 4},
                },
            },
        )

    client = OpenRouterClient(
        api_key="synthetic-no-live-key",
        base_url="https://openrouter.test/api/v1",
        transport=httpx.MockTransport(handler),
    )
    result = explain_case(world["operator"], world["case"].pk, QUESTION, client=client)
    request = AIRequest.objects.get()
    assert result["cost_usd"] == "0.000100" and len(calls) == 1
    assert request.provider == "synthetic-provider" and request.usage["reasoning_tokens"] == 3
    assert request.usage["cached_tokens"] == 4 and request.latency_ms is not None


@pytest.mark.parametrize("cost", ["NaN", "-1", "Infinity", "not-a-number"])
def test_invalid_provider_cost_is_unknown(cost):
    parsed = parse_response({"choices": [{"message": {"content": "{}"}}], "usage": {"cost": cost}})
    assert parsed.cost_usd is None


def test_circuit_five_failures_and_one_probe(prepared):
    world, context = prepared
    for _ in range(5):
        _, request = start(prepared)
        settle_request(request.pk, cost=None, error_code="upstream_error")
    with pytest.raises(AssistantUnavailable):
        start(prepared)
    RouteControl.objects.filter(model=MODEL).update(open_until=timezone.now() - timedelta(seconds=1))
    probe_run, probe = start(prepared)
    with pytest.raises(AssistantUnavailable):
        start(prepared)
    settle_request(probe.pk, cost=Decimal("0.0001"))
    route = RouteControl.objects.get(model=MODEL)
    assert route.open_until is None and route.probe_request is None
    assert probe_run.attempts == 1


def test_auth_failure_disables_route_without_secret_echo(prepared):
    world, _ = prepared
    _, request = start(prepared)
    fake = FakeClient(error=("auth_failed", False))
    with pytest.raises(AssistantUnavailable) as caught:
        execute_request(world["operator"], request.pk, payload=payload_for(prepared), client=fake)
    assert caught.value.get_codes() == "ai_auth_failed"
    assert RouteControl.objects.get(model=MODEL).disabled
    assert balances(request) == [(0, 0)] * 4
    with pytest.raises(AssistantUnavailable):
        start(prepared)


def test_offline_reconcile_command_is_idempotent(prepared):
    _, request = start(prepared)
    settle_request(request.pk, cost=None)
    output = StringIO()
    for _ in range(2):
        call_command(
            "reconcile_usage",
            request_id=request.pk,
            receipt_id="synthetic-cli-receipt",
            cost_usd="0.0001",
            stdout=output,
        )
    assert balances(request) == [(Decimal("0.0001"), 0)] * 4
    assert "settled" in output.getvalue()


def test_twenty_starts_respect_slots_with_plenty_of_money(prepared, settings):
    settings.AI_MAX_CONCURRENT_RUNS = 3
    settings.AI_MAX_CONCURRENT_RUNS_PER_TENANT = 3
    barrier = threading.Barrier(20)
    outcomes = []

    def race():
        try:
            barrier.wait(timeout=15)
            start(prepared)
            outcomes.append("ok")
        except AssistantBudgetExceeded:
            outcomes.append("cap")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            connection.close()

    threads = [threading.Thread(target=race) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["cap"] * 17 + ["ok"] * 3
    assert AIRequest.objects.count() == 3


def test_unknown_cannot_be_freed_without_authoritative_receipt(prepared):
    _, request = start(prepared)
    settle_request(request.pk, cost=None)
    with pytest.raises(AssistantUnavailable):
        settle_request(request.pk, cost=Decimal(0))
    assert balances(request) == [(0, request.reserved_usd)] * 4


def test_duplicate_generation_keeps_second_reservation_and_trips_gate(prepared):
    world, _ = prepared
    first = FakeClient(reply=citing_reply)
    explain_case(world["operator"], world["case"].pk, QUESTION, client=first)
    generation = AIRequest.objects.get().generation_id

    class Duplicate(FakeClient):
        def complete(self, payload):
            result = super().complete(payload)
            result.generation_id = generation
            return result

    with pytest.raises(AssistantUnavailable):
        explain_case(world["operator"], world["case"].pk, QUESTION, client=Duplicate(reply=citing_reply))
    second = AIRequest.objects.get(attempt=1, state="unknown")
    assert second.cost_usd is None and second.ledgers.get(rank=0).reserved_usd == second.reserved_usd
    assert RouteControl.objects.get(model="__system__").disabled


def test_validation_crash_does_not_lose_known_billing(prepared, monkeypatch):
    world, _ = prepared

    def crash(*args, **kwargs):
        raise ValueError("synthetic validator crash")

    monkeypatch.setattr("assistant.services.validate_answer", crash)
    with pytest.raises(ValueError):
        explain_case(world["operator"], world["case"].pk, QUESTION, client=FakeClient(reply=citing_reply))
    request = AIRequest.objects.get()
    assert request.state == "settled"
    assert balances(request) == [(Decimal("0.000321"), 0)] * 4


def test_lower_configured_cap_is_enforced_without_rounding_up(prepared, settings):
    settings.AI_MONTHLY_SYSTEM_LIMIT_USD = "0.0000009"
    with pytest.raises(AssistantBudgetExceeded):
        start(prepared)
    assert not AIRequest.objects.exists()


def test_repair_and_retry_limits_are_persistent(prepared):
    world, context = prepared
    run, request = start(prepared)
    settle_request(request.pk, cost=Decimal(0))
    repair = reserve_request(
        world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound, purpose="repair"
    )
    settle_request(repair.pk, cost=Decimal(0))
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(
            world["operator"],
            run.pk,
            model=MODEL,
            input_token_bound=context.input_token_bound,
            purpose="repair",
        )
    retry = reserve_request(
        world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound, purpose="retry"
    )
    settle_request(retry.pk, cost=Decimal(0))
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(
            world["operator"],
            run.pk,
            model="openai/gpt-4.1-mini",
            input_token_bound=context.input_token_bound,
            purpose="fallback",
        )
    assert run.requests.count() == 3


def test_failure_requires_explicit_bounded_retry(prepared):
    world, context = prepared
    run, request = start(prepared)
    settle_request(request.pk, cost=None, error_code="timeout_after_dispatch")
    with pytest.raises(AssistantBudgetExceeded):
        reserve_request(world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound)
    retry = reserve_request(
        world["operator"], run.pk, model=MODEL, input_token_bound=context.input_token_bound, purpose="retry"
    )
    assert retry.attempt == 2 and request.ledgers.get(rank=3).reserved_usd == request.reserved_usd * 2


def test_price_approval_change_before_dispatch_releases_unsent_intent(prepared, settings):
    world, _ = prepared
    _, request = start(prepared)
    settings.AI_PRICE_SNAPSHOT = {**settings.AI_PRICE_SNAPSHOT, "version": "synthetic-new-version"}
    fake = FakeClient(reply=citing_reply)
    with pytest.raises(AssistantUnavailable):
        execute_request(world["operator"], request.pk, payload=payload_for(prepared), client=fake)
    assert not fake.payloads and balances(request) == [(0, 0)] * 4
