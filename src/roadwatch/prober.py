"""HEAD-probe camera image URLs and classify each as healthy or rejected.

A camera is healthy only if the response is exactly HTTP 200 with media
type image/jpeg (case-insensitive, ignoring parameters like charset).
Redirects are never followed -- some Python/urllib configurations turn a
redirected HEAD into a GET, which would silently change the probe's
semantics. Never falls back to GET.
"""

from __future__ import annotations

import http.client
import string
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime

DEFAULT_WORKERS = 8
DEFAULT_TIMEOUT = 10.0
MAX_ATTEMPTS = 2  # one retry
USER_AGENT = "RoadWatch-Prober/0.1"
_RETRIABLE_REASONS = {"timeout", "network_error"}
# Keep existing percent-encoding intact ('%' is safe) while still encoding
# raw spaces and other unsafe characters.
_URL_SAFE_CHARS = "%" + string.punctuation.replace("%", "")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    # Override the http_error_30x methods directly, not just
    # redirect_request: the base http_error_30x implementations parse the
    # Location header (via urlparse) before ever calling redirect_request,
    # so a malformed Location would raise there regardless of what
    # redirect_request does. Returning None here short-circuits before
    # that parsing, so the response surfaces as its original status code.
    def http_error_301(self, req, fp, code, msg, headers):
        return None

    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirectHandler())


@dataclass(frozen=True)
class ProbeResult:
    object_id: int
    attempted: bool
    status: str  # "ok" or "rejected"
    reason: str | None
    http_status: int | None
    content_type: str | None
    checked_at: datetime | None


def normalize_url(raw_url: str) -> str:
    """Percent-encode spaces (and similar) without double-encoding."""
    return urllib.parse.quote(raw_url, safe=_URL_SAFE_CHARS)


def classify_response(http_status: int, content_type: str | None) -> tuple[str, str | None]:
    """Pure classification of an already-received HEAD response."""
    if http_status != 200:
        return "rejected", f"http_{http_status}"
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type != "image/jpeg":
        return "rejected", "wrong_content_type"
    return "ok", None


def _is_valid_http_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        _ = parsed.port  # also raises ValueError/OverflowError on a bad or out-of-range port
    except (ValueError, OverflowError):
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and bool(parsed.hostname)


def _do_head(
    opener: urllib.request.OpenerDirector, url: str, timeout: float
) -> tuple[int | None, str | None, str | None]:
    """Send one HEAD request. Returns (http_status, content_type, error_reason)."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.headers.get("Content-Type"), None
    except urllib.error.HTTPError as exc:
        content_type = exc.headers.get("Content-Type") if exc.headers else None
        return exc.code, content_type, None
    except TimeoutError:
        return None, None, "timeout"
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            return None, None, "timeout"
        return None, None, "network_error"
    except (http.client.InvalidURL, ValueError):
        return None, None, "invalid_url"
    except OSError:
        # Must come before HTTPException: http.client.RemoteDisconnected is
        # both (it subclasses ConnectionResetError and BadStatusLine), and
        # should stay a retriable network_error rather than a terminal
        # malformed_response.
        return None, None, "network_error"
    except http.client.HTTPException:
        return None, None, "malformed_response"


def probe_one(
    object_id: int,
    url: str,
    timeout: float = DEFAULT_TIMEOUT,
    opener: urllib.request.OpenerDirector | None = None,
) -> ProbeResult:
    """Probe a single camera's image URL. Never raises for ordinary failures."""
    if not _is_valid_http_url(url):
        return ProbeResult(object_id, False, "rejected", "invalid_url", None, None, None)

    opener = opener or _build_opener()
    normalized_url = normalize_url(url)

    http_status: int | None = None
    content_type: str | None = None
    error_reason: str | None = None
    for attempt in range(MAX_ATTEMPTS):
        http_status, content_type, error_reason = _do_head(opener, normalized_url, timeout)
        retriable = error_reason in _RETRIABLE_REASONS or (
            http_status is not None and http_status >= 500
        )
        if not retriable or attempt == MAX_ATTEMPTS - 1:
            break

    if error_reason == "invalid_url":
        return ProbeResult(object_id, False, "rejected", "invalid_url", None, None, None)

    checked_at = datetime.now(UTC)
    if error_reason is not None:
        return ProbeResult(object_id, True, "rejected", error_reason, None, None, checked_at)

    status, reason = classify_response(http_status, content_type)  # type: ignore[arg-type]
    return ProbeResult(object_id, True, status, reason, http_status, content_type, checked_at)


def probe_cameras(
    targets: list[tuple[int, str]],
    workers: int = DEFAULT_WORKERS,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[ProbeResult]:
    """Probe many cameras concurrently with a bounded thread pool."""
    opener = _build_opener()
    results: list[ProbeResult] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(probe_one, object_id, url, timeout, opener)
            for object_id, url in targets
        ]
        for future in as_completed(futures):
            results.append(future.result())
    return results
