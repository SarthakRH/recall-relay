"""OpenRouter chat completion client for the prototype (master guide §9.2, §9.5; ADR-0003).

One request per call and no implicit retries. The key is read from the server environment
only when a request is actually sent, and it never appears in errors or logs. Tests pass a
fake client or an httpx mock transport; checkpoint 2 makes no live call.
"""

import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import httpx

# Route allowlist with the approved price ceilings, USD per million tokens (§9.1).
PRICE_CEILINGS = {
    "google/gemini-2.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "openai/gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
}
MAX_OUTPUT_TOKENS = 2048
TIMEOUT = httpx.Timeout(connect=5.0, read=45.0, write=45.0, pool=5.0)


class ModelRequestError(Exception):
    """A request that failed. `charged` says whether cost may have been incurred."""

    def __init__(self, code: str, *, charged: bool = False, status: int | None = None, detail=None):
        super().__init__(code)
        self.code = code
        self.charged = charged
        self.status = status
        self.detail = detail  # Bounded diagnostics only: see failure_detail(). Never a response body.


@dataclass
class ModelResponse:
    content: str
    model: str
    generation_id: str
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: Decimal | None
    provider: str = ""
    usage: dict = field(default_factory=dict)
    # T12: [{"id", "name", "arguments"}] as returned; validated and executed only by the orchestrator.
    tool_calls: list = field(default_factory=list)


def build_payload(messages: list[dict], schema: dict | None = None, *, model: str, tools=None) -> dict:
    """Strict-schema payload, or (T12) an exploratory tool turn: exactly one of the two.

    A tool turn carries the fixed registry definitions and lets the model choose among them. It
    never carries a response schema, plugins or provider fallback. It does NOT send
    `parallel_tool_calls`: the route's endpoints do not list that parameter, and with
    `require_parameters` OpenRouter then finds no endpoint. The server enforces bounded serial
    execution: at most
    MAX_TOOLS_PER_RESPONSE calls run per model response, MAX_TOOL_EXECUTIONS per run, and only the
    permitted tools, one at a time.
    """
    if model not in PRICE_CEILINGS:
        raise ModelRequestError("model_not_allowed")
    if (schema is None) == (tools is None):
        raise ModelRequestError("payload_mode_invalid")
    prompt_price, completion_price = PRICE_CEILINGS[model]
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "stream": False,
        "provider": {
            "require_parameters": True,
            "allow_fallbacks": False,
            "data_collection": "deny",
            "zdr": True,
            "max_price": {"prompt": float(prompt_price), "completion": float(completion_price)},
        },
        "usage": {"include": True},
    }
    if tools is not None:
        payload.update({"tools": tools, "tool_choice": "auto"})
    else:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "case_explanation", "strict": True, "schema": schema},
        }
    return payload


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
        return parsed if parsed.is_finite() and parsed >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def parse_response(body: dict) -> ModelResponse:
    try:
        message = body["choices"][0]["message"]
        content = message.get("content")
        raw_calls = message.get("tool_calls") or []
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ModelRequestError("malformed_response", charged=True) from exc
    if not isinstance(raw_calls, list):
        raise ModelRequestError("malformed_response", charged=True)
    usage = body.get("usage") or {}
    if not isinstance(usage, dict):
        raise ModelRequestError("malformed_response", charged=True)

    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}
    if not isinstance(prompt_details, dict) or not isinstance(completion_details, dict):
        raise ModelRequestError("malformed_response", charged=True)

    def token_count(value):
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    return ModelResponse(
        content=content if isinstance(content, str) else "",
        model=str(body.get("model") or ""),
        generation_id=str(body.get("id") or "")[:200],
        prompt_tokens=token_count(usage.get("prompt_tokens")),
        completion_tokens=token_count(usage.get("completion_tokens")),
        cost_usd=_decimal(usage.get("cost")),
        provider=str(body.get("provider") or "")[:100],
        usage={
            "prompt_tokens": token_count(usage.get("prompt_tokens")),
            "completion_tokens": token_count(usage.get("completion_tokens")),
            "reasoning_tokens": token_count(completion_details.get("reasoning_tokens")),
            "cached_tokens": token_count(prompt_details.get("cached_tokens")),
        },
        tool_calls=[_tool_call(call) for call in raw_calls[:MAX_RETURNED_TOOL_CALLS]]
        + [{"id": "", "name": "", "arguments": ""}] * min(1, len(raw_calls) - MAX_RETURNED_TOOL_CALLS),
    )


# Calls beyond this are not kept; one blank marker makes the orchestrator reject the response's excess.
MAX_RETURNED_TOOL_CALLS = 4


def _tool_call(call) -> dict:
    """Bounded strings only. A malformed entry becomes blank fields, which validation then rejects."""
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict):
        return {"id": "", "name": "", "arguments": ""}

    def text(value, limit):
        return value[:limit] if isinstance(value, str) else ""

    return {
        "id": text(call.get("id"), 100),
        "name": text(function.get("name"), 60),
        # Over-long arguments are cut and so fail JSON parsing: rejected, never executed.
        "arguments": text(function.get("arguments"), 4000),
    }


_REASONS = (  # Fixed classes chosen by pattern; the provider's message text is never stored.
    ("no_endpoints_found", re.compile(r"no endpoints")),
    ("parameter_unsupported", re.compile(r"parameter.*support|support.*parameter")),
    ("data_policy_no_route", re.compile(r"data policy|zdr|zero data|privacy|data collection")),
    ("price_limit_no_route", re.compile(r"max_price|price")),
)
_CODE_SHAPE = re.compile(r"[A-Za-z0-9_.-]{1,40}")


def failure_detail(response) -> dict:
    """HTTP status, the provider's short error code and a fixed reason class. Never the body or message."""
    detail = {"http_status": int(response.status_code), "provider_code": None, "reason": "unclassified"}
    try:
        error = json.loads(response.content).get("error")
    except (ValueError, AttributeError, TypeError):
        return detail
    if not isinstance(error, dict):
        return detail
    code = error.get("code")
    if isinstance(code, int) and not isinstance(code, bool) and 0 < code < 1000:
        detail["provider_code"] = str(code)
    elif isinstance(code, str) and _CODE_SHAPE.fullmatch(code):
        detail["provider_code"] = code
    message = error.get("message")
    if isinstance(message, str):
        lowered = message.lower()
        detail["reason"] = "other"
        for reason, pattern in _REASONS:
            if pattern.search(lowered):
                detail["reason"] = reason
                break
    return detail


# Status → (error code, whether the request may have been charged). §9.5: no automatic retry here.
_STATUS_CODES = {401: "auth_failed", 403: "auth_failed", 402: "insufficient_funds", 429: "rate_limited"}


class OpenRouterClient:
    def __init__(self, *, api_key: str | None = None, base_url: str | None = None, transport=None):
        self._api_key = api_key
        self._base_url = (base_url or os.environ.get("OPENROUTER_BASE_URL") or "").rstrip("/")
        self._transport = transport

    def __repr__(self):
        return "OpenRouterClient(<key hidden>)"

    def complete(self, payload: dict, *, request_id=None) -> ModelResponse:
        if request_id is None:
            raise ModelRequestError("reservation_required")
        from django.db import connection

        if connection.in_atomic_block:
            raise ModelRequestError("transaction_open")
        from assistant.controls import claim_transport

        claim_transport(request_id, payload)
        return self._post(payload)

    def _post(self, payload: dict) -> ModelResponse:
        """Private one-shot transport; the public complete() requires a durable reservation."""
        api_key = self._api_key or os.environ.get("OPENROUTER_API_KEY") or ""
        if not api_key or (self._transport is None and self._base_url != "https://openrouter.ai/api/v1"):
            raise ModelRequestError("not_configured")
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False, transport=self._transport) as client:
                response = client.post(
                    self._base_url + "/chat/completions",
                    headers={"Authorization": "Bearer " + api_key},
                    json=payload,
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # Never reached the provider, so nothing was sent or billed.
            raise ModelRequestError("connect_failed") from None
        except httpx.TimeoutException:
            # Sent but no answer: the provider may still bill it (§9.4 step 6).
            raise ModelRequestError("timeout_after_dispatch", charged=True) from None
        except httpx.HTTPError:
            raise ModelRequestError("transport_error", charged=True) from None

        if response.status_code in _STATUS_CODES:
            raise ModelRequestError(
                _STATUS_CODES[response.status_code],
                status=response.status_code,
                detail=failure_detail(response),
            )
        if response.status_code >= 400:
            raise ModelRequestError(
                "upstream_error", charged=True, status=response.status_code, detail=failure_detail(response)
            )
        try:
            body = json.loads(response.content, parse_float=Decimal)
        except ValueError:
            raise ModelRequestError("malformed_response", charged=True) from None
        if not isinstance(body, dict):
            raise ModelRequestError("malformed_response", charged=True)
        return parse_response(body)
