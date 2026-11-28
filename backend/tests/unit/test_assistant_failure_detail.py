"""Failed provider requests keep only the HTTP status, a short code and a fixed reason class (no DB)."""

import json

import httpx
import pytest

from assistant.client import ModelRequestError, OpenRouterClient, failure_detail

SECRET_TEXT = "SECRET-PROMPT-FRAGMENT sk-or-v1-abcdef"


def response(status, body):
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return httpx.Response(status, content=content)


def test_no_endpoints_error_is_classified_without_keeping_the_message():
    detail = failure_detail(
        response(
            404,
            {"error": {"code": 404, "message": f"No endpoints found that support all params {SECRET_TEXT}"}},
        )
    )
    assert detail == {"http_status": 404, "provider_code": "404", "reason": "no_endpoints_found"}
    assert SECRET_TEXT not in json.dumps(detail)


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("Provider does not support parameter parallel_tool_calls", "parameter_unsupported"),
        ("No allowed providers: data policy", "data_policy_no_route"),
        ("Something unusual happened", "other"),
    ],
)
def test_other_reasons_use_fixed_classes(message, reason):
    assert failure_detail(response(400, {"error": {"code": 400, "message": message}}))["reason"] == reason


@pytest.mark.parametrize(
    "body", [b"<html>bad gateway</html>", b"[]", b"null", json.dumps({"error": "text"}).encode()]
)
def test_unparseable_or_unexpected_bodies_give_status_only(body):
    assert failure_detail(response(502, body)) == {
        "http_status": 502,
        "provider_code": None,
        "reason": "unclassified",
    }


def test_provider_code_must_be_short_and_plain():
    long_or_odd = failure_detail(response(400, {"error": {"code": "a b" + "x" * 80, "message": "x"}}))
    assert long_or_odd["provider_code"] is None
    assert failure_detail(response(400, {"error": {"code": "invalid_prompt", "message": "x"}}))[
        "provider_code"
    ] == ("invalid_prompt")


def _client(status, body):
    transport = httpx.MockTransport(lambda request: response(status, body))
    return OpenRouterClient(
        api_key="synthetic-test-key", base_url="https://openrouter.ai/api/v1", transport=transport
    )


def test_upstream_error_carries_status_and_class_but_not_the_body():
    client = _client(404, {"error": {"code": 404, "message": f"No endpoints found {SECRET_TEXT}"}})
    with pytest.raises(ModelRequestError) as raised:
        client._post({"model": "x"})
    exc = raised.value
    assert (exc.code, exc.charged, exc.status) == ("upstream_error", True, 404)
    assert exc.detail == {"http_status": 404, "provider_code": "404", "reason": "no_endpoints_found"}
    assert SECRET_TEXT not in repr(vars(exc)) and SECRET_TEXT not in str(exc)


def test_mapped_statuses_keep_their_codes_and_gain_detail():
    with pytest.raises(ModelRequestError) as raised:
        _client(429, {"error": {"code": 429, "message": "slow down"}})._post({"model": "x"})
    assert raised.value.code == "rate_limited" and raised.value.detail["http_status"] == 429


def test_tool_turn_payload_has_only_parameters_the_route_accepts():
    """2026-11-22: the Azure endpoint lacks `parallel_tool_calls`, so require_parameters found no route."""
    from assistant import agent_tools as tools
    from assistant.client import build_payload

    payload = build_payload(
        [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
        model="openai/gpt-4.1-mini",
        tools=tools.definitions_for(["get_case_context"]),
    )
    assert set(payload) == {
        "model",
        "messages",
        "temperature",
        "max_tokens",
        "stream",
        "provider",
        "usage",
        "tools",
        "tool_choice",
    }
    assert (
        payload["provider"]["require_parameters"] is True and payload["provider"]["allow_fallbacks"] is False
    )
