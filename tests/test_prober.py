"""Tests for the HEAD-based camera health prober.

All HTTP is served by local loopback http.server instances -- the
tests/conftest.py socket guard fails any test that reaches outside loopback.
"""

from __future__ import annotations

import http.server
import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from roadwatch import prober

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text())


@dataclass
class RouteSpec:
    # One (status, headers) pair per call; the last entry repeats once exhausted.
    responses: list[tuple[int, dict[str, str]]] = field(default_factory=lambda: [(200, {})])
    delay: float = 0.0


def _make_handler(
    routes: dict[str, RouteSpec], hits: dict[str, int], methods: list[str]
) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            methods.append("HEAD")
            hits[self.path] = hits.get(self.path, 0) + 1
            spec = routes.get(self.path)
            if spec is None:
                self.send_response(404)
                self.end_headers()
                return
            if spec.delay:
                time.sleep(spec.delay)
            idx = min(hits[self.path] - 1, len(spec.responses) - 1)
            status, headers = spec.responses[idx]
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()

        def do_GET(self) -> None:
            methods.append("GET")
            self.send_response(405)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    return Handler


@contextmanager
def run_server(
    routes: dict[str, RouteSpec],
    hits: dict[str, int] | None = None,
    methods: list[str] | None = None,
) -> Iterator[tuple[str, dict[str, int], list[str]]]:
    hits = hits if hits is not None else {}
    methods = methods if methods is not None else []
    handler = _make_handler(routes, hits, methods)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}", hits, methods
    finally:
        server.shutdown()
        thread.join()


def _closed_port_url() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/x.jpg"


# --- classify_response: pure function -----------------------------------------------------


@pytest.mark.parametrize(
    ("status", "content_type", "expected_status", "expected_reason"),
    [
        (200, "image/jpeg", "ok", None),
        (200, "IMAGE/JPEG", "ok", None),
        (200, "image/jpeg; charset=binary", "ok", None),
        (200, "text/html", "rejected", "wrong_content_type"),
        (200, None, "rejected", "wrong_content_type"),
        (404, "image/jpeg", "rejected", "http_404"),
        (302, None, "rejected", "http_302"),
        (500, "text/html", "rejected", "http_500"),
    ],
)
def test_classify_response(status, content_type, expected_status, expected_reason) -> None:
    result_status, reason = prober.classify_response(status, content_type)
    assert result_status == expected_status
    assert reason == expected_reason


# --- probe_one: real loopback HTTP behaviour ------------------------------------------------


def test_200_jpeg_is_kept() -> None:
    routes = {"/good.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/good.jpg", timeout=2.0)
    assert result.status == "ok"
    assert result.reason is None
    assert result.http_status == 200
    assert result.attempted is True
    assert result.checked_at is not None
    assert methods == ["HEAD"]


def test_404_is_rejected() -> None:
    routes = {"/missing.jpg": RouteSpec([(404, {"Content-Type": "text/html"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/missing.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "http_404"
    assert result.http_status == 404


def test_200_with_html_content_type_is_rejected() -> None:
    routes = {"/x.jpg": RouteSpec([(200, {"Content-Type": "text/html"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "wrong_content_type"


def test_200_with_missing_content_type_is_rejected() -> None:
    routes = {"/x.jpg": RouteSpec([(200, {})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "wrong_content_type"


def test_redirect_is_not_followed_and_is_rejected() -> None:
    routes = {
        "/x.jpg": RouteSpec([(302, {"Location": "/other.jpg"})]),
        "/other.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})]),
    }
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "http_302"
    assert hits.get("/other.jpg", 0) == 0
    assert methods == ["HEAD"]


def test_5xx_retried_once_then_succeeds() -> None:
    routes = {
        "/x.jpg": RouteSpec(
            [(500, {"Content-Type": "text/html"}), (200, {"Content-Type": "image/jpeg"})]
        )
    }
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "ok"
    assert hits["/x.jpg"] == 2
    assert methods == ["HEAD", "HEAD"]


def test_5xx_exhausts_single_retry_and_is_rejected() -> None:
    routes = {"/x.jpg": RouteSpec([(500, {}), (500, {})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "http_500"
    assert hits["/x.jpg"] == 2


def test_timeout_is_rejected() -> None:
    routes = {"/slow.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})], delay=2.0)}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/slow.jpg", timeout=0.2)
    assert result.status == "rejected"
    assert result.reason == "timeout"
    assert result.http_status is None


def test_network_error_is_rejected() -> None:
    url = _closed_port_url()
    result = prober.probe_one(1, url, timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "network_error"
    assert result.http_status is None


@pytest.mark.parametrize("url", ["not-a-url", "ftp://example.com/x.jpg", "", "mailto:a@b.com"])
def test_invalid_url_is_rejected_without_a_network_call(url: str) -> None:
    result = prober.probe_one(1, url, timeout=2.0)
    assert result.attempted is False
    assert result.status == "rejected"
    assert result.reason == "invalid_url"
    assert result.checked_at is None


def test_url_with_raw_spaces_is_percent_encoded() -> None:
    routes = {"/US-98%20at%20SR-281.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/US-98 at SR-281.jpg", timeout=2.0)
    assert result.status == "ok"
    assert hits["/US-98%20at%20SR-281.jpg"] == 1


def test_preexisting_percent_encoding_is_not_double_encoded() -> None:
    routes = {"/a%20b.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/a%20b.jpg", timeout=2.0)
    assert result.status == "ok"
    assert hits["/a%20b.jpg"] == 1
    assert hits.get("/a%2520b.jpg", 0) == 0


# --- probe_one: driven by recorded HEAD fixtures -------------------------------------------


def test_recorded_200_fixture_drives_probe_one() -> None:
    fixture = _load_fixture("head_200_ok.json")
    routes = {"/chan-9422_h.jpg": RouteSpec([(fixture["status"], fixture["headers"])])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/chan-9422_h.jpg", timeout=2.0)
    assert result.status == "ok"
    assert result.reason is None
    assert result.http_status == fixture["status"]
    assert result.content_type == fixture["headers"]["Content-Type"]
    assert methods == ["HEAD"]


def test_recorded_404_fixture_drives_probe_one() -> None:
    fixture = _load_fixture("head_404_missing.json")
    routes = {"/chan-999999_h.jpg": RouteSpec([(fixture["status"], fixture["headers"])])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/chan-999999_h.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "http_404"
    assert result.http_status == fixture["status"]
    assert methods == ["HEAD"]


# --- probe_one: malformed responses and malformed/invalid URLs ------------------------------


def test_malformed_status_line_is_rejected_as_malformed_response() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    host, port = sock.getsockname()

    def serve_one() -> None:
        conn, _ = sock.accept()
        try:
            conn.recv(4096)
            conn.sendall(b"NOT A VALID STATUS LINE\r\n\r\n")
        finally:
            conn.close()

    thread = threading.Thread(target=serve_one, daemon=True)
    thread.start()
    try:
        result = prober.probe_one(1, f"http://{host}:{port}/x.jpg", timeout=2.0)
    finally:
        thread.join()
        sock.close()

    assert result.status == "rejected"
    assert result.reason == "malformed_response"
    assert result.attempted is True


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:bad/x.jpg",
        "http://127.0.0.1:99999/x.jpg",
        "http://[::1/x.jpg",
    ],
)
def test_malformed_url_is_rejected_without_a_network_call(url: str) -> None:
    result = prober.probe_one(1, url, timeout=2.0)
    assert result.attempted is False
    assert result.status == "rejected"
    assert result.reason == "invalid_url"
    assert result.checked_at is None


def test_302_with_malformed_location_is_rejected_as_http_302() -> None:
    routes = {"/x.jpg": RouteSpec([(302, {"Location": "http://[bad"})])}
    with run_server(routes) as (base_url, hits, methods):
        result = prober.probe_one(1, f"{base_url}/x.jpg", timeout=2.0)
    assert result.status == "rejected"
    assert result.reason == "http_302"
    assert result.http_status == 302
    assert methods == ["HEAD"]


@contextmanager
def _raw_malformed_status_server() -> Iterator[str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    host, port = sock.getsockname()

    def serve_one() -> None:
        try:
            conn, _ = sock.accept()
        except OSError:
            return
        try:
            conn.recv(4096)
            conn.sendall(b"NOT A VALID STATUS LINE\r\n\r\n")
        finally:
            conn.close()

    thread = threading.Thread(target=serve_one, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}/x.jpg"
    finally:
        thread.join()
        sock.close()


def test_probe_cameras_batch_mixes_good_malformed_and_bad_port() -> None:
    routes = {"/good.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})])}
    with run_server(routes) as (base_url, hits, methods), _raw_malformed_status_server() as bad_url:
        results = prober.probe_cameras(
            [
                (1, f"{base_url}/good.jpg"),
                (2, bad_url),
                (3, "http://127.0.0.1:99999/x.jpg"),
            ],
            workers=4,
            timeout=2.0,
        )
    assert len(results) == 3
    by_id = {r.object_id: r for r in results}
    assert by_id[1].status == "ok"
    assert by_id[2].status == "rejected"
    assert by_id[2].reason == "malformed_response"
    assert by_id[3].status == "rejected"
    assert by_id[3].reason == "invalid_url"
    assert by_id[3].attempted is False


def test_probe_cameras_never_falls_back_to_get() -> None:
    routes = {
        "/a.jpg": RouteSpec([(200, {"Content-Type": "image/jpeg"})]),
        "/b.jpg": RouteSpec([(404, {})]),
    }
    with run_server(routes) as (base_url, hits, methods):
        results = prober.probe_cameras(
            [(1, f"{base_url}/a.jpg"), (2, f"{base_url}/b.jpg")], workers=4, timeout=2.0
        )
    assert {r.object_id: r.status for r in results} == {1: "ok", 2: "rejected"}
    assert "GET" not in methods
