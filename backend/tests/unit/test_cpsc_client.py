"""T09 CPSC retrieval client against fake HTTP responses (no network).

Response bodies are SYNTHETIC variants of the saved public record, built in memory.
"""

import io
import json
import socket
import urllib.error
from datetime import UTC, date, datetime
from email.message import Message
from pathlib import Path

import pytest
from django.conf import settings

from recalls import cpsc_adapter as cpsc
from recalls import cpsc_client as client

PUBLIC = json.loads(
    (Path(settings.REPO_ROOT) / "evaluation/fixtures/public/cpsc-recall-25036.json").read_bytes()
)[0]
DAY = date(2024, 11, 7)
JSON_TYPE = "application/json; charset=utf-8"
FIXED_NOW = datetime(2026, 10, 11, 6, 25, 33, tzinfo=UTC)


def record(**changes) -> dict:
    """A SYNTHETIC copy of the public record with the given fields replaced."""
    return {**json.loads(json.dumps(PUBLIC)), **changes}


def body(*records) -> bytes:
    return json.dumps(list(records)).encode("utf-8")


class FakeTransport:
    """Returns prepared responses and records what was requested."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, *, timeout, max_bytes):
        self.calls.append({"url": url, "timeout": timeout, "max_bytes": max_bytes})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        status, content_type, payload, final_url = response
        return client.RawResponse(status, content_type, payload, final_url or url)


def ok(payload, content_type=JSON_TYPE, final_url=None):
    return (200, content_type, payload, final_url)


def fetch(transport, start=DAY, end=DAY, **kwargs):
    return client.fetch_publish_window(start, end, transport=transport, now=lambda: FIXED_NOW, **kwargs)


# --- The request -------------------------------------------------------------------------------


def test_the_url_is_the_fixed_official_host_with_the_observed_parameters():
    transport = FakeTransport(ok(body(record())))
    fetch(transport, timeout=4, max_bytes=50_000)

    assert transport.calls == [
        {
            "url": "https://www.saferproducts.gov/RestWebServices/Recall"
            "?format=json&LastPublishDateStart=2024-11-07&LastPublishDateEnd=2024-11-07",
            "timeout": 4,
            "max_bytes": 50_000,
        }
    ]


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [
        (date(2024, 11, 8), date(2024, 11, 7), "window_invalid"),
        (date(1969, 12, 31), date(1970, 1, 1), "window_invalid"),
        (datetime(2024, 11, 7, tzinfo=UTC), date(2024, 11, 7), "window_invalid"),
        (date(2024, 11, 1), date(2024, 11, 8), "window_too_wide"),  # 8 days > 7.
    ],
)
def test_windows_are_bounded_before_any_request(start, end, code):
    transport = FakeTransport()
    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(transport, start=start, end=end)
    assert failure.value.code == code and transport.calls == []


def test_a_seven_day_window_is_allowed():
    result = fetch(FakeTransport(ok(b"[]")), start=date(2024, 11, 1), end=date(2024, 11, 7))
    assert (result.start, result.end) == (date(2024, 11, 1), date(2024, 11, 7))


# --- Results -----------------------------------------------------------------------------------


def test_a_window_feeds_the_adapter_with_provenance():
    other = record(RecallID=10083, RecallNumber="25033", Title="Another notice (synthetic)")
    result = fetch(FakeTransport(ok(body(record(), other))))

    assert [n.source_id for n in result.response.notices] == ["10086", "10083"]
    provenance = result.response.provenance
    assert provenance.source_url == client.window_url(DAY, DAY)
    assert provenance.retrieved_at == FIXED_NOW and provenance.http_status == 200


def test_an_empty_window_is_valid_and_claims_nothing():
    result = fetch(FakeTransport(ok(b"[]")))  # As observed: HTTP 200, JSON, body "[]".

    assert result.response.notices == () and result.response.provenance.byte_length == 2


def test_a_record_published_outside_the_window_rejects_the_response():
    ignored_filter = body(record(), record(RecallID=3020, LastPublishDate="2024-11-08T00:00:00"))

    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(FakeTransport(ok(ignored_filter)))
    assert failure.value.code == "outside_window" and "3020" in str(failure.value)


def test_a_changed_response_for_the_same_window_is_an_amendment():
    first = fetch(FakeTransport(ok(body(record())))).response.notices[0]
    remedy = [{"Name": "Contact Govee for a free replacement heater (synthetic change)."}]
    again = fetch(FakeTransport(ok(body(record(Remedies=remedy))))).response.notices[0]

    assert cpsc.classify(first.content_hash, again) == "amended"
    assert cpsc.changed_fields(first.original, again) == ["Remedies"]


@pytest.mark.parametrize(
    ("response", "kwargs", "code"),
    [
        ((503, "text/html", b"<html>Service Unavailable</html>", None), {}, "http_status"),
        (ok(b"<!DOCTYPE html><html>Maintenance</html>"), {}, "html_body"),
        (ok(body(record()), content_type="text/html; charset=utf-8"), {}, "not_json_content_type"),
        (ok(b'{"Message":"An error has occurred."}'), {}, "not_array"),
        (ok(body(record(RecallID="10086"))), {}, "missing_essential_field"),  # Upstream schema changed.
        (ok(b"x" * 101), {"max_bytes": 100}, "too_large"),
        (ok(body(*(record(RecallID=i) for i in range(1, 4)))), {"max_records": 2}, "too_many_records"),
        (ok(body(record()), final_url="https://evil.example/Recall"), {}, "unexpected_url"),
        (cpsc.CpscResponseError("timeout", "no complete response"), {}, "timeout"),
    ],
    ids=[
        "server_error",
        "html_200",
        "html_content_type",
        "error_object",
        "schema_change",
        "oversized",
        "too_many_records",
        "moved_host",
        "timeout",
    ],
)
def test_unexpected_responses_fail_explicitly(response, kwargs, code):
    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(FakeTransport(response), **kwargs)
    assert failure.value.code == code


# --- The real urllib transport, with a fake connection ----------------------------------------


class FakeHttpResponse(io.BytesIO):
    def __init__(self, payload, status=200, content_type=JSON_TYPE, url=None):
        super().__init__(payload)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def transport_with(monkeypatch, outcome):
    transport = client.UrllibTransport()
    opened = []

    def fake_open(request, timeout):
        opened.append((request.full_url, timeout, request.get_header("Accept")))
        if isinstance(outcome, Exception):
            raise outcome
        outcome._url = outcome._url or request.full_url
        return outcome

    monkeypatch.setattr(transport, "_open", fake_open)
    return transport, opened


def test_the_urllib_transport_reads_one_bounded_response(monkeypatch):
    transport, opened = transport_with(monkeypatch, FakeHttpResponse(body(record())))
    result = fetch(transport)

    assert len(result.response.notices) == 1
    assert opened == [(client.window_url(DAY, DAY), client.TIMEOUT_SECONDS, "application/json")]


def test_the_urllib_transport_fails_rather_than_truncating(monkeypatch):
    transport, _ = transport_with(monkeypatch, FakeHttpResponse(b"[" + b" " * 200 + b"]"))
    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(transport, max_bytes=100)
    assert failure.value.code == "too_large"


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (TimeoutError("read timed out"), "timeout"),
        (urllib.error.URLError(TimeoutError("connect timed out")), "timeout"),
        (urllib.error.URLError(ConnectionRefusedError("refused")), "network"),
        (client._RedirectRefused("HTTP 302 redirect to https://evil.example/ refused"), "redirect_refused"),
    ],
)
def test_the_urllib_transport_maps_connection_failures(monkeypatch, error, code):
    transport, _ = transport_with(monkeypatch, error)
    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(transport)
    assert failure.value.code == code


def test_the_urllib_transport_reports_an_http_error_status(monkeypatch):
    headers = Message()
    headers["Content-Type"] = "text/html"
    error = urllib.error.HTTPError(
        client.window_url(DAY, DAY), 500, "Server Error", headers, io.BytesIO(b"oops")
    )
    transport, _ = transport_with(monkeypatch, error)
    with pytest.raises(cpsc.CpscResponseError) as failure:
        fetch(transport)
    assert failure.value.code == "http_status"


def test_redirects_are_refused_by_the_handler():
    handler = client._NoRedirect()
    with pytest.raises(client._RedirectRefused, match="evil.example"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/Recall")


def test_no_test_here_reaches_the_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert fetch(FakeTransport(ok(b"[]"))).response.notices == ()
