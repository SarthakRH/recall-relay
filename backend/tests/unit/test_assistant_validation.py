"""Assistant prototype: answer validation, request building and client errors (no DB, no network)."""

import json
from decimal import Decimal

import httpx
import pytest

from assistant.client import MAX_OUTPUT_TOKENS, ModelRequestError, OpenRouterClient, build_payload
from assistant.services import reserve_amount
from assistant.validation import ABSTAIN_SUMMARY, ANSWER_SCHEMA, validate_answer

SOURCES = {
    "identifier:1": "Model H7131",
    "evidence:2": "Label photo transcribed: GOVEE H7131, SN 22A-0098.",
}
FAKE_KEY = "test-only-not-a-real-key-7f3a"  # Test value; never a real credential.


def codes(result):
    return [e["code"] for e in result.errors]


def answer(**overrides):
    base = {
        "assessment": "possible_match",
        "summary": "The stock label shows model H7131, which the notice lists.",
        "missing_fields": ["date_code"],
        "citations": [
            {"source_id": "identifier:1", "quote": "H7131", "claim": "The notice lists H7131."},
            {"source_id": "evidence:2", "quote": "GOVEE H7131", "claim": "The label shows H7131."},
        ],
    }
    base.update(overrides)
    return json.dumps(base)


def test_valid_answer_passes():
    result = validate_answer(answer(), SOURCES)
    assert result.ok, result.errors
    assert result.answer["assessment"] == "possible_match"


def test_invented_quote_is_rejected_and_abstains():
    bad = answer(
        citations=[{"source_id": "evidence:2", "quote": "GOVEE H7132", "claim": "Label says H7131."}]
    )
    result = validate_answer(bad, SOURCES)
    assert not result.ok
    assert codes(result) == ["quote_not_in_source"]
    assert result.answer["assessment"] == "insufficient_evidence"
    assert result.answer["summary"] == ABSTAIN_SUMMARY
    assert result.answer["citations"] == []


def test_unknown_source_is_rejected():
    bad = answer(citations=[{"source_id": "evidence:999", "quote": "H7131", "claim": "x"}])
    assert codes(validate_answer(bad, SOURCES)) == ["source_not_provided"]


def test_identifier_not_in_stored_data_is_rejected():
    bad = answer(summary="The notice lists H7131 and also H9999, so this is a match.")
    result = validate_answer(bad, SOURCES)
    assert codes(result) == ["unsupported_identifier"]
    assert "H9999" not in json.dumps(result.diagnostics) + " ".join(result.messages)


@pytest.mark.parametrize(
    "summary",
    ["This batch is safe to sell.", "The item is not recalled.", "Stock is cleared.", "No action needed."],
)
def test_clearance_language_is_rejected(summary):
    result = validate_answer(answer(summary=summary), SOURCES)
    assert "clearance" in codes(result)
    assert result.answer["assessment"] == "insufficient_evidence"


def test_abstention_without_citations_is_valid():
    result = validate_answer(
        answer(
            assessment="insufficient_evidence",
            summary="The evidence does not show a date code.",
            missing_fields=["date_code", "label_photo"],
            citations=[],
        ),
        SOURCES,
    )
    assert result.ok, result.errors


def test_non_abstaining_answer_needs_citations():
    assert not validate_answer(answer(citations=[]), SOURCES).ok


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps(["list"]),
        json.dumps({"assessment": "possible_match"}),
        answer(assessment="safe"),
        answer(missing_fields=["colour"]),
        answer(extra="x"),
        answer(summary="x" * 1001),
        answer(citations=[{"source_id": "evidence:2", "quote": "GOVEE", "claim": "c", "extra": 1}]),
    ],
)
def test_malformed_answers_abstain(raw):
    result = validate_answer(raw, SOURCES)
    assert not result.ok
    assert result.answer["assessment"] == "insufficient_evidence"


def test_extra_top_level_key_is_rejected():
    raw = json.dumps({**json.loads(answer()), "approve": True})
    assert not validate_answer(raw, SOURCES).ok


def test_payload_follows_request_policy():
    payload = build_payload(
        [{"role": "user", "content": "q"}], ANSWER_SCHEMA, model="google/gemini-2.5-flash-lite"
    )
    provider = payload["provider"]
    assert provider["zdr"] is True and provider["data_collection"] == "deny"
    assert provider["allow_fallbacks"] is False and provider["require_parameters"] is True
    assert provider["max_price"] == {"prompt": 0.10, "completion": 0.40}
    assert payload["temperature"] == 0 and payload["max_tokens"] == MAX_OUTPUT_TOKENS
    assert payload["stream"] is False
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in payload and "tool_choice" not in payload


def test_unlisted_model_is_refused():
    with pytest.raises(ModelRequestError) as exc:
        build_payload([], ANSWER_SCHEMA, model="openrouter/auto")
    assert exc.value.code == "model_not_allowed"


def test_reserve_is_worst_case_at_ceiling_prices():
    # 8192 × $0.10/M + 2048 × $0.40/M = $0.0016384, rounded up to the micro-dollar.
    assert reserve_amount(8192, "google/gemini-2.5-flash-lite") == Decimal("0.001639")
    assert reserve_amount(8192, "openai/gpt-4.1-mini") == Decimal("0.006554")


def _client(handler):
    return OpenRouterClient(
        api_key=FAKE_KEY, base_url="https://openrouter.test/api/v1", transport=httpx.MockTransport(handler)
    )


def test_successful_response_parses_usage_and_sends_key_only_in_header():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content.decode()
        body = {
            "id": "gen-123",
            "model": "google/gemini-2.5-flash-lite",
            "choices": [{"message": {"content": answer()}}],
            "usage": {"prompt_tokens": 800, "completion_tokens": 90, "cost": 0.0001234},
        }
        return httpx.Response(200, json=body)

    result = _client(handler)._post({"model": "m", "messages": []})
    assert seen["auth"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in seen["body"]
    assert result.generation_id == "gen-123"
    assert result.cost_usd == Decimal("0.0001234")
    assert (result.prompt_tokens, result.completion_tokens) == (800, 90)


@pytest.mark.parametrize(
    ("status", "code", "charged"),
    [
        (401, "auth_failed", False),
        (403, "auth_failed", False),
        (402, "insufficient_funds", False),
        (429, "rate_limited", False),
        (500, "upstream_error", True),
    ],
)
def test_status_codes_map_without_retry(status, code, charged):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, json={"error": {"message": f"echo {FAKE_KEY}"}})

    with pytest.raises(ModelRequestError) as exc:
        _client(handler)._post({})
    assert (exc.value.code, exc.value.charged) == (code, charged)
    assert len(calls) == 1
    assert FAKE_KEY not in str(exc.value) and FAKE_KEY not in repr(exc.value)


def test_timeout_after_dispatch_is_charged_and_connect_failure_is_not():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ModelRequestError) as exc:
        _client(timeout)._post({})
    assert (exc.value.code, exc.value.charged) == ("timeout_after_dispatch", True)
    with pytest.raises(ModelRequestError) as exc:
        _client(refused)._post({})
    assert (exc.value.code, exc.value.charged) == ("connect_failed", False)
    assert exc.value.__cause__ is None


def test_missing_key_is_not_configured(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = OpenRouterClient(base_url="https://openrouter.test/api/v1", transport=httpx.MockTransport(None))
    with pytest.raises(ModelRequestError) as exc:
        client._post({})
    assert exc.value.code == "not_configured"
    assert "key hidden" in repr(_client(lambda r: None))
