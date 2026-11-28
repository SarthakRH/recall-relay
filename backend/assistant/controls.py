"""Shared T11 gate. Lock order: global gate -> system -> tenant -> user -> run -> request -> route.

No network I/O occurs inside these transactions. Unknown requests keep their reservation;
reconciliation uses the original bucket links, even after midnight/month rollover.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied

from assistant.client import MAX_OUTPUT_TOKENS, PRICE_CEILINGS, ModelRequestError, OpenRouterClient
from assistant.models import AIRequest, AssistantRun, RouteControl, SpendLedger
from common.scoping import get_active_membership

MICRO = Decimal("0.000001")
ACTIVE = ("reserved", "dispatched", "sending")


class AssistantUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The assistant is unavailable. Continue the review manually."
    default_code = "ai_unavailable"


class AssistantBudgetExceeded(APIException):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_detail = "The assistant spending or request cap has been reached. Continue manually."
    default_code = "AI_BUDGET_EXCEEDED"


def money(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result < 0:
            raise ValueError
        return result.quantize(MICRO, rounding=ROUND_UP)
    except (ValueError, InvalidOperation):
        raise AssistantUnavailable(code="ai_invalid_accounting") from None


def system_bucket(now=None):
    return "system:" + (now or timezone.now()).astimezone(UTC).strftime("%Y-%m")


def budget_specs(run, now):
    now = now.astimezone(UTC)
    return [
        (system_bucket(now), 0, settings.AI_MONTHLY_SYSTEM_LIMIT_USD),
        (f"tenant:{run.tenant_id}:{now:%Y-%m}", 1, settings.AI_MONTHLY_TENANT_LIMIT_USD),
        (f"user:{run.actor_id}:{now:%Y-%m-%d}", 2, settings.AI_DAILY_USER_LIMIT_USD),
        (f"run:{run.pk}", 3, settings.AI_RUN_LIMIT_USD),
    ]


def route_policy(model, now=None):
    now = now or timezone.now()
    if model not in PRICE_CEILINGS:
        raise AssistantUnavailable(code="ai_model_not_allowed")
    snapshot = settings.AI_PRICE_SNAPSHOT
    try:
        expires = datetime.fromisoformat(snapshot["valid_until"])
        approved = datetime.fromisoformat(snapshot["approved_at"])
        prices = tuple(Decimal(str(p)) for p in snapshot["routes"][model])
        if (
            not snapshot["version"]
            or expires.tzinfo is None
            or approved.tzinfo is None
            or not approved <= now < expires
            or len(prices) != 2
            or any(
                not p.is_finite() or p < 0 or p > cap
                for p, cap in zip(prices, PRICE_CEILINGS[model], strict=True)
            )
            or snapshot.get("text_only_no_extra_fees") is not True
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise AssistantUnavailable(code="ai_price_unapproved") from None
    return snapshot["version"]


def reserve_amount(input_token_bound, model):
    if (
        model not in PRICE_CEILINGS
        or not isinstance(input_token_bound, int)
        or not 0 < input_token_bound <= 8192
    ):
        raise AssistantUnavailable(code="ai_unbounded_request")
    prompt, output = PRICE_CEILINGS[model]
    return money((input_token_bound * prompt + MAX_OUTPUT_TOKENS * output) / Decimal(1_000_000))


def _enabled(ctx):
    if not settings.AI_ENABLED:
        raise AssistantUnavailable("The assistant is turned off.", code="ai_disabled")
    member = get_active_membership(ctx.user, ctx.tenant.pk)
    if member is None:
        raise PermissionDenied(code="no_active_membership")
    if settings.APP_MODE != "demo" or member.tenant.mode != "demo":
        raise AssistantUnavailable(code="ai_demo_only")


def _lock_budgets(specs):
    rows = []
    for name, rank, limit in specs:
        money(limit)  # Validate without rounding a configured cap upward.
        limit = Decimal(str(limit)).quantize(MICRO, rounding=ROUND_DOWN)
        SpendLedger.objects.get_or_create(name=name, defaults={"rank": rank, "limit_usd": limit})
        row = SpendLedger.objects.select_for_update().get(name=name)
        # Configuration changes can lower an existing cap; never silently raise it.
        if limit < row.limit_usd:
            row.limit_usd = limit
            row.save(update_fields=["limit_usd", "updated_at"])
        rows.append(row)
    return rows


def _request_locks(request_id):
    _mutex()
    # Immutable links; every operation locks budgets before the run/request.
    ref = AIRequest.objects.get(pk=request_id)
    rows = list(SpendLedger.objects.select_for_update().filter(requests=ref).order_by("rank", "name"))
    run = AssistantRun.objects.select_for_update().get(pk=ref.run_id)
    request = AIRequest.objects.select_for_update().get(pk=request_id)
    return rows, run, request


def _mutex():
    # Stable cross-period lock also serializes slot acquisition at UTC rollover.
    return _route("__system__")


def _route(model):
    RouteControl.objects.get_or_create(model=model)
    return RouteControl.objects.select_for_update().get(model=model)


def reserve_request(ctx, run_id, *, model, input_token_bound, purpose="continuation"):
    """T12 entry point for EVERY continuation/repair/retry/fallback; no automatic retries."""
    _enabled(ctx)
    amount = reserve_amount(input_token_bound, model)
    with transaction.atomic():
        if _mutex().disabled:
            raise AssistantUnavailable(code="ai_accounting_blocked")
        now = timezone.now()
        version = route_policy(model, now)
        ref = AssistantRun.objects.get(pk=run_id, tenant=ctx.tenant, actor=ctx.user)
        rows = _lock_budgets(budget_specs(ref, now))
        run = AssistantRun.objects.select_for_update().get(pk=run_id)
        if (
            run.deadline_at is None
            or now >= run.deadline_at
            or run.attempts >= min(5, settings.AI_MAX_MODEL_ATTEMPTS_PER_RUN)
        ):
            raise AssistantBudgetExceeded(code="ai_attempt_or_deadline_limit")
        if purpose not in {"initial", "continuation", "retry", "fallback", "repair"}:
            raise AssistantUnavailable(code="ai_attempt_purpose_invalid")
        previous = run.requests.order_by("-attempt").first()
        if purpose == "initial" and previous is not None:
            raise AssistantBudgetExceeded(code="ai_attempt_limit")
        if (
            purpose in {"retry", "fallback"}
            and run.requests.filter(purpose__in=["retry", "fallback"]).exists()
        ):
            raise AssistantBudgetExceeded(code="ai_retry_or_fallback_limit")
        if purpose == "repair" and run.requests.filter(purpose="repair").exists():
            raise AssistantBudgetExceeded(code="ai_repair_limit")
        if previous and previous.error_code and purpose not in {"retry", "fallback"}:
            raise AssistantBudgetExceeded(code="ai_explicit_retry_required")
        if previous and model != previous.model and purpose != "fallback":
            raise AssistantBudgetExceeded(code="ai_explicit_fallback_required")
        if run.requests.filter(state__in=ACTIVE).exists():
            raise AssistantBudgetExceeded(code="ai_run_busy")
        if AIRequest.objects.filter(state__in=ACTIVE).count() >= settings.AI_MAX_CONCURRENT_RUNS:
            raise AssistantBudgetExceeded(code="ai_concurrency_limit")
        if (
            AIRequest.objects.filter(run__tenant=ctx.tenant, state__in=ACTIVE).count()
            >= settings.AI_MAX_CONCURRENT_RUNS_PER_TENANT
        ):
            raise AssistantBudgetExceeded(code="ai_concurrency_limit")
        for row in rows:
            if row.blocked:
                raise AssistantUnavailable(code="ai_accounting_blocked")
            if row.spent_usd + row.reserved_usd + amount > row.limit_usd:
                raise AssistantBudgetExceeded()
        route = _route(model)
        if route.disabled or (route.open_until and (now < route.open_until or route.probe_request)):
            raise AssistantUnavailable(code="ai_circuit_open")
        run.attempts += 1
        run.reserved_usd += amount
        run.save(update_fields=["attempts", "reserved_usd"])
        request = AIRequest.objects.create(
            run=run,
            attempt=run.attempts,
            purpose=purpose,
            model=model,
            price_version=version,
            reserved_usd=amount,
            input_token_bound=input_token_bound,
        )
        request.ledgers.set(rows)
        for row in rows:
            row.reserved_usd += amount
            row.save(update_fields=["reserved_usd", "updated_at"])
        if route.open_until:
            route.probe_request = request.id
            route.save(update_fields=["probe_request"])
        return request


def create_run(ctx, case, question, context, model):
    _enabled(ctx)
    if case.tenant_id != ctx.tenant.pk:
        raise PermissionDenied(code="wrong_tenant")
    # Roll back run creation too if reservation fails.
    with transaction.atomic():
        run = AssistantRun.objects.create(
            tenant=ctx.tenant,
            case=case,
            actor=ctx.user,
            question=question,
            model=model,
            case_version=context.case_version,
            context_sha256=context.sha256,
            input_token_bound=context.input_token_bound,
            reserved_usd=0,
            deadline_at=timezone.now() + timedelta(seconds=180),
        )
        reserve_request(
            ctx, run.pk, model=model, input_token_bound=context.input_token_bound, purpose="initial"
        )
        run.refresh_from_db()
        return run


def dispatch_request(ctx, request_id, *, payload):
    """Claim exactly once before transport. A crashed sent attempt must be reconciled, never replayed."""
    _enabled(ctx)
    with transaction.atomic():
        _, run, request = _request_locks(request_id)
        if run.tenant_id != ctx.tenant.pk or run.actor_id != ctx.user.pk:
            raise PermissionDenied()
        if route_policy(request.model) != request.price_version:
            raise AssistantUnavailable(code="ai_price_changed")
        if _route("__system__").disabled:
            raise AssistantUnavailable(code="ai_accounting_blocked")
        if request.state != "reserved" or timezone.now() >= run.deadline_at:
            raise AssistantUnavailable(code="ai_dispatch_refused")
        route = _route(request.model)
        if route.disabled or (route.open_until and route.probe_request != request.pk):
            raise AssistantUnavailable(code="ai_circuit_open")
        validate_payload(request, payload)
        request.payload_sha256 = payload_hash(payload)
        request.state = "dispatched"
        request.save(update_fields=["state", "payload_sha256"])
        return request


def settle_request(
    request_id,
    *,
    cost,
    generation_id="",
    receipt_id="",
    status_value=None,
    error_code="",
    usage=None,
    actual_model="",
    provider="",
    latency_ms=None,
    fields=None,
):
    """Trusted provider receipt boundary; call only after validating authoritative usage.

    None means unknown, never zero. Idempotent by request and globally unique receipt/generation.
    A conflicting receipt is rejected; an overrun is booked in full and blocks affected budgets.
    """
    cost = None if cost is None else money(cost)
    with transaction.atomic():
        rows, run, request = _request_locks(request_id)
        previous_state = request.state
        if request.state == "settled":
            if (cost is not None and cost != request.cost_usd) or (
                receipt_id and request.receipt_id != receipt_id
            ):
                raise AssistantUnavailable(code="ai_receipt_conflict")
            return request
        if previous_state == "unknown" and cost is not None and not receipt_id:
            raise AssistantUnavailable(code="ai_authoritative_usage_required")
        if generation_id and request.generation_id and generation_id != request.generation_id:
            raise AssistantUnavailable(code="ai_receipt_conflict")
        if receipt_id and AIRequest.objects.filter(receipt_id=receipt_id).exclude(pk=request.pk).exists():
            raise AssistantUnavailable(code="ai_receipt_conflict")
        if (
            generation_id
            and AIRequest.objects.filter(generation_id=generation_id).exclude(pk=request.pk).exists()
        ):
            raise AssistantUnavailable(code="ai_receipt_conflict")
        if cost is not None:
            for row in rows:
                row.reserved_usd -= request.reserved_usd
                row.spent_usd += cost
                if cost > request.reserved_usd:
                    row.blocked = True
                row.save(update_fields=["reserved_usd", "spent_usd", "blocked", "updated_at"])
            request.state = "settled"
            request.cost_usd = cost
            request.overrun_usd = max(Decimal(0), cost - request.reserved_usd)
            request.settled_at = timezone.now()
            request.receipt_id = receipt_id
        else:
            request.state = "unknown"
        request.generation_id = generation_id or request.generation_id
        request.error_code = error_code or request.error_code
        request.usage = usage or request.usage
        request.actual_model = actual_model or request.actual_model
        request.provider = provider or request.provider
        request.latency_ms = latency_ms if latency_ms is not None else request.latency_ms
        request.save()
        if cost is not None and cost > request.reserved_usd:
            gate = _mutex()
            gate.disabled = True
            gate.save(update_fields=["disabled"])
        route = _route(request.model)
        # Reconciliation of an already unknown outcome must not count a second failure/probe.
        if previous_state != "unknown":
            was_probe = route.probe_request == request.pk
            if was_probe:
                route.probe_request = None
            now = timezone.now()
            if error_code in {
                "auth_failed",
                "insufficient_funds",
                "rate_limited",
                "upstream_error",
                "connect_failed",
                "timeout_after_dispatch",
                "transport_error",
                "malformed_response",
            }:
                if now - route.window_at >= timedelta(minutes=5):
                    route.window_at, route.failures = now, 0
                route.failures += 1
                if error_code in {"auth_failed", "insufficient_funds"}:
                    route.disabled = True
                if route.failures >= 5:
                    route.open_until = now + timedelta(minutes=5)
            elif was_probe and cost is not None:
                route.failures, route.open_until = 0, None
            elif was_probe:
                route.open_until = now + timedelta(minutes=5)
            route.save()
        for name, value in (fields or {}).items():
            if name not in {
                "answer",
                "validation_errors",
                "diagnostics",
                "prompt_tokens",
                "completion_tokens",
            }:
                raise ValueError("Unsupported run result field")
            setattr(run, name, value)
        known = list(run.requests.filter(state="settled").values_list("cost_usd", flat=True))
        unknown = run.requests.exclude(state="settled").exists()
        run.cost_usd = None if unknown else sum(known, Decimal(0))
        run.generation_id = request.generation_id
        run.error_code = error_code
        run.status = (
            AssistantRun.Status.COST_UNKNOWN
            if unknown
            else (
                status_value
                or (
                    AssistantRun.Status.ABSTAINED
                    if run.validation_errors
                    else AssistantRun.Status.ANSWERED
                    if run.answer
                    else AssistantRun.Status.FAILED
                )
            )
        )
        run.completed_at = timezone.now()
        run.save()
        return request


def reconcile_usage(request_id, *, receipt_id, cost, generation_id="", **metadata):
    if not receipt_id or len(receipt_id) > 200 or cost is None:
        raise AssistantUnavailable(code="ai_authoritative_usage_required")
    return settle_request(
        request_id, receipt_id=receipt_id, cost=cost, generation_id=generation_id, **metadata
    )


def release_abandoned_request(request_id):
    """Trusted recovery for an attempt whose worker job can never run again (T12 lifecycle repair).

    The caller must already have established that the job is terminal, which fences out the old worker.
    The state is decided under this module's locks, so a concurrent dispatch cannot be released as free:
    `reserved` (never dispatched, so never sent) is released at zero cost; `dispatched`/`sending`
    becomes `unknown`, which frees the transport slot but keeps the full reservation. Anything already
    settled or unknown is left unchanged. Returns the action taken.
    """
    with transaction.atomic():
        _, _, request = _request_locks(request_id)
        if request.state == "reserved":
            settle_request(request_id, cost=Decimal(0), error_code="abandoned_unsent")
            return "released_unsent"
        if request.state in ("dispatched", "sending"):
            settle_request(request_id, cost=None, error_code="worker_lost")
            return "marked_unknown"
        return "unchanged"


def payload_hash(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def tool_route_approved(model, now=None):
    """T12: tool turns need the route approved for tool calling in the same dated snapshot."""
    route_policy(model, now)
    approved = settings.AI_PRICE_SNAPSHOT.get("tool_calling_routes")
    return isinstance(approved, list) and model in approved


def conversation_bound(messages, tools):
    """Conservative bound for a tool turn: the full JSON bytes, which cover every content byte."""
    from assistant.context import MESSAGE_OVERHEAD_TOKENS

    encoded = json.dumps(messages, ensure_ascii=False) + json.dumps(tools, ensure_ascii=False)
    return MESSAGE_OVERHEAD_TOKENS + len(encoded.encode("utf-8"))


def _validate_tool_messages(messages):
    """System, user, then assistant tool-call turns each answered by exactly matching tool results."""
    if len(messages) < 2 or [m.get("role") for m in messages[:2]] != ["system", "user"]:
        raise ValueError
    if any(set(m) != {"role", "content"} or not isinstance(m["content"], str) for m in messages[:2]):
        raise ValueError
    pending = []
    for message in messages[2:]:
        role = message.get("role")
        if role == "assistant" and not pending:
            calls = message.get("tool_calls")
            if set(message) != {"role", "content", "tool_calls"} or message["content"] not in (None, ""):
                raise ValueError
            if not isinstance(calls, list) or not calls:
                raise ValueError
            for call in calls:
                if (
                    set(call) != {"id", "type", "function"}
                    or call["type"] != "function"
                    or set(call["function"]) != {"name", "arguments"}
                    or not isinstance(call["id"], str)
                    or not isinstance(call["function"]["name"], str)
                    or not isinstance(call["function"]["arguments"], str)
                ):
                    raise ValueError
                pending.append(call["id"])
        elif role == "tool" and pending:
            if set(message) != {"role", "tool_call_id", "content"} or not isinstance(message["content"], str):
                raise ValueError
            if message["tool_call_id"] != pending.pop(0):
                raise ValueError
        else:
            raise ValueError
    if pending:
        raise ValueError


def validate_payload(request, payload):
    from assistant.client import build_payload
    from assistant.context import _token_bound

    try:
        messages = payload["messages"]
        if "tools" in payload:
            from assistant.agent_tools import definitions_valid

            tools = payload["tools"]
            if not tool_route_approved(request.model) or not definitions_valid(tools):
                raise ValueError
            _validate_tool_messages(messages)
            expected = build_payload(messages, model=request.model, tools=tools)
            bound = conversation_bound(messages, tools)
        else:
            schema = payload["response_format"]["json_schema"]["schema"]
            expected = build_payload(messages, schema, model=request.model)
            if any(not isinstance(m["content"], str) for m in messages):
                raise ValueError
            bound = _token_bound(messages) + len(json.dumps(schema).encode("utf-8"))
        if payload != expected or bound > request.input_token_bound:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, ModelRequestError):
        raise AssistantUnavailable(code="ai_payload_refused") from None


def claim_transport(request_id, payload):
    """The real transport cannot send a payload without consuming a durable dispatch intent."""
    with transaction.atomic():
        rows, run, request = _request_locks(request_id)
        from accounts.models import Tenant, User
        from common.scoping import TenantContext

        user = User.objects.get(pk=run.actor_id)
        tenant = Tenant.objects.get(pk=run.tenant_id)
        _enabled(TenantContext(user=user, tenant=tenant, membership=None))
        if route_policy(request.model) != request.price_version:
            raise AssistantUnavailable(code="ai_price_changed")
        if _route("__system__").disabled:
            raise AssistantUnavailable(code="ai_accounting_blocked")
        if (
            request.state != "dispatched"
            or request.payload_sha256 != payload_hash(payload)
            or timezone.now() >= run.deadline_at
            or any(row.blocked for row in rows)
        ):
            raise AssistantUnavailable(code="ai_dispatch_refused")
        route = _route(request.model)
        if route.disabled or (route.open_until and route.probe_request != request.pk):
            raise AssistantUnavailable(code="ai_circuit_open")
        request.state = "sending"
        request.save(update_fields=["state"])


def execute_request(ctx, request_id, *, payload, client):
    """Shared one-shot execution for the read-only assistant and future T12 worker.

    No retry, fallback or tool orchestration. Billing is committed before answer validation.
    The caller MUST NOT enclose external I/O in its own database transaction.
    """
    from time import monotonic

    request = AIRequest.objects.get(pk=request_id)
    # Ownership is checked before any cleanup, so a foreign caller cannot release a slot.
    if request.run.tenant_id != ctx.tenant.pk or request.run.actor_id != ctx.user.pk:
        raise PermissionDenied()
    try:
        dispatch_request(ctx, request_id, payload=payload)
    except Exception:
        # Only a still-unsent intent can be released. A duplicate execution cannot settle
        # another writer's dispatched/sending attempt as free.
        with transaction.atomic():
            _, _, current = _request_locks(request_id)
            if current.state == "reserved":
                settle_request(request_id, cost=Decimal(0), error_code="dispatch_refused")
        raise
    started = monotonic()
    try:
        if isinstance(client, OpenRouterClient):
            response = client.complete(payload, request_id=request_id)
        else:
            # Fake providers use the same durable one-shot claim as the real transport.
            claim_transport(request_id, payload)
            response = client.complete(payload)
    except ModelRequestError as exc:
        settle_request(request_id, cost=None if exc.charged else Decimal(0), error_code=exc.code)
        unavailable = AssistantUnavailable(code=f"ai_{exc.code}")
        unavailable.failure_detail = getattr(exc, "detail", None)  # Status/class only, for the failed step.
        raise unavailable from None
    except Exception:
        settle_request(request_id, cost=None, error_code="unexpected_transport")
        raise AssistantUnavailable(code="ai_transport_error") from None
    try:
        cost = money(response.cost_usd) if response.cost_usd is not None else None
    except AssistantUnavailable:
        cost = None
    try:
        return _settle_response(request_id, response, cost, started)
    except AssistantUnavailable:
        settle_request(request_id, cost=None, error_code="usage_identity_conflict")
        with transaction.atomic():
            gate = _mutex()
            gate.disabled = True
            gate.save(update_fields=["disabled"])
        raise AssistantUnavailable(code="ai_accounting_blocked") from None


def _settle_response(request_id, response, cost, started):
    from time import monotonic

    settle_request(
        request_id,
        cost=cost,
        generation_id=response.generation_id,
        actual_model=response.model,
        provider=getattr(response, "provider", ""),
        usage=getattr(response, "usage", {}),
        latency_ms=max(0, int((monotonic() - started) * 1000)),
    )
    return response


def record_result(
    request_id,
    *,
    status_value,
    answer,
    validation_errors,
    diagnostics,
    prompt_tokens=None,
    completion_tokens=None,
):
    """Persist validated read-only content independently of already-settled billing."""
    with transaction.atomic():
        _, run, _ = _request_locks(request_id)
        run.answer = answer
        run.validation_errors = validation_errors
        run.diagnostics = diagnostics
        run.prompt_tokens = prompt_tokens
        run.completion_tokens = completion_tokens
        if run.cost_usd is not None:
            run.status = status_value
        run.save()
        return run
