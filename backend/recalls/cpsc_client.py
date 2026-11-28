"""Bounded retrieval of one CPSC publish-date window, fed to `cpsc_adapter` (T09 checkpoint 2).

Uses the feed behavior observed on 2026-10-11:
- `GET https://www.saferproducts.gov/RestWebServices/Recall?format=json&LastPublishDateStart=
  YYYY-MM-DD&LastPublishDateEnd=YYYY-MM-DD` applies the filter; a one-day window (start = end)
  returns exactly that day's `LastPublishDate` records, and adjacent days do not overlap.
- An empty window is HTTP 200, `application/json; charset=utf-8`, body `[]`.
Not observed, so not relied on: multi-day window limits, any result cap or paging, error bodies.
Every returned record must therefore fall inside the requested window, or the whole response is
rejected; a filter that was silently ignored cannot pass as a valid window.

No persistence, scheduling, watermark or freshness claim here: a result says only what this one
response contained. The host and path are fixed; callers supply dates only. Redirects are refused.
"""

import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from recalls.cpsc_adapter import CpscResponse, CpscResponseError, parse_response

HOST = "www.saferproducts.gov"
PATH = "/RestWebServices/Recall"
TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # Observed one-day windows: 2 B to 27 KB.
MAX_RECORDS = 500
MAX_WINDOW_DAYS = 7
EARLIEST_DATE = date(1970, 1, 1)


@dataclass(frozen=True)
class RawResponse:
    status: int
    content_type: str
    body: bytes
    final_url: str


@dataclass(frozen=True)
class WindowResult:
    start: date
    end: date
    response: CpscResponse  # Notices plus provenance. An empty window carries no coverage claim.


class UrllibTransport:
    """HTTPS GET with a timeout, no redirects and a byte cap that fails instead of truncating."""

    def __call__(self, url: str, *, timeout: float, max_bytes: int) -> RawResponse:
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "RecallRelay/1 (read-only recall monitor)"},
        )
        try:
            with self._open(request, timeout) as response:
                body = response.read(max_bytes + 1)
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                final_url = response.geturl()
        except _RedirectRefused as exc:
            raise CpscResponseError("redirect_refused", str(exc)) from exc
        except urllib.error.HTTPError as exc:  # A non-2xx answer: report its status.
            return RawResponse(exc.code, exc.headers.get("Content-Type", "") if exc.headers else "", b"", url)
        except TimeoutError as exc:
            raise CpscResponseError("timeout", f"no complete response within {timeout} s") from exc
        except (urllib.error.URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):  # A connect timeout.
                raise CpscResponseError("timeout", f"no connection within {timeout} s") from exc
            raise CpscResponseError("network", f"request failed: {exc}") from exc
        if len(body) > max_bytes:
            raise CpscResponseError("too_large", f"response exceeds the {max_bytes}-byte limit")
        return RawResponse(status, content_type, body, final_url)

    def _open(self, request, timeout):
        return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)


class _RedirectRefused(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _RedirectRefused(f"HTTP {code} redirect to {newurl} refused")


def window_url(start: date, end: date) -> str:
    query = urllib.parse.urlencode(
        {"format": "json", "LastPublishDateStart": start.isoformat(), "LastPublishDateEnd": end.isoformat()}
    )
    return f"https://{HOST}{PATH}?{query}"


def fetch_publish_window(
    start: date,
    end: date,
    *,
    transport=None,
    timeout: float = TIMEOUT_SECONDS,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_records: int = MAX_RECORDS,
    max_window_days: int = MAX_WINDOW_DAYS,
    now=None,
) -> WindowResult:
    """Fetch notices whose LastPublishDate is in [start, end] (inclusive). Raises CpscResponseError."""
    if not (isinstance(start, date) and isinstance(end, date)) or isinstance(start, datetime):
        raise CpscResponseError("window_invalid", "start and end must be dates")
    if start > end or start < EARLIEST_DATE:
        raise CpscResponseError("window_invalid", f"window {start}..{end} is reversed or out of range")
    if (end - start) + timedelta(days=1) > timedelta(days=max_window_days):
        raise CpscResponseError("window_too_wide", f"window {start}..{end} exceeds {max_window_days} days")

    url = window_url(start, end)
    raw = (transport or UrllibTransport())(url, timeout=timeout, max_bytes=max_bytes)
    if raw.final_url != url:
        raise CpscResponseError("unexpected_url", f"response came from {raw.final_url}, not {url}")
    if len(raw.body) > max_bytes:  # Also enforced here for any transport.
        raise CpscResponseError("too_large", f"response exceeds the {max_bytes}-byte limit")
    response = parse_response(
        raw.body,
        source_url=url,
        retrieved_at=(now or (lambda: datetime.now(UTC)))(),
        http_status=raw.status,
        content_type=raw.content_type,
        max_bytes=max_bytes,
        max_records=max_records,
    )
    outside = [n.source_id for n in response.notices if not start <= n.last_publish_date <= end]
    if outside:
        raise CpscResponseError(
            "outside_window",
            f"{len(outside)} record(s) published outside {start}..{end} (for example RecallID {outside[0]});"
            " the date filter may have been ignored",
        )
    return WindowResult(start, end, response)
