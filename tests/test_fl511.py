"""Tests for the FL511 ArcGIS FeatureServer fetcher.

All HTTP is served by a local loopback http.server instance (see
`fake_arcgis_server` below) -- the tests/conftest.py socket guard fails any
test that reaches outside loopback.
"""

from __future__ import annotations

import http.client
import http.server
import json
import socket
import threading
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from roadwatch import fl511

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SAMPLE_ROWS = json.loads((FIXTURES_DIR / "fl511_sample_rows.json").read_text())["rows"]

Responder = Callable[[dict[str, list[str]]], tuple[int, dict]]


@contextmanager
def fake_arcgis_server(responder: Responder) -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            status, body_obj = responder(params)
            body = json.dumps(body_obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}/layer"
    finally:
        server.shutdown()
        thread.join()


def _feature(row: dict) -> dict:
    return {"attributes": row}


def test_fetch_cameras_pages_until_exhausted() -> None:
    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": len(SAMPLE_ROWS)}
        offset = int(params.get("resultOffset", ["0"])[0])
        if offset == 0:
            page = SAMPLE_ROWS[:2]
            return 200, {"features": [_feature(r) for r in page], "exceededTransferLimit": True}
        page = SAMPLE_ROWS[2:]
        return 200, {"features": [_feature(r) for r in page]}

    with fake_arcgis_server(responder) as base_url:
        cameras = fl511.fetch_cameras(base_url=base_url, timeout=5.0)

    assert len(cameras) == len(SAMPLE_ROWS)
    assert {c.object_id for c in cameras} == {1, 2, 428, 429, 1789}


def test_fetch_cameras_raises_on_arcgis_error_body() -> None:
    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        return 200, {"error": {"code": 400, "message": "boom"}}

    with fake_arcgis_server(responder) as base_url, pytest.raises(fl511.FL511Error):
        fl511.fetch_cameras(base_url=base_url, timeout=5.0)


def test_fetch_cameras_raises_on_count_mismatch() -> None:
    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": 999}
        return 200, {"features": [_feature(r) for r in SAMPLE_ROWS]}

    with fake_arcgis_server(responder) as base_url, pytest.raises(fl511.FL511Error):
        fl511.fetch_cameras(base_url=base_url, timeout=5.0)


def test_fetch_cameras_raises_on_empty_page_claiming_more_rows() -> None:
    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": 5}
        return 200, {"features": [], "exceededTransferLimit": True}

    with fake_arcgis_server(responder) as base_url, pytest.raises(fl511.FL511Error):
        fl511.fetch_cameras(base_url=base_url, timeout=5.0)


def _synthetic_row(object_id: int, latitude: object, longitude: object) -> dict:
    # Synthetic: the live FL511 layer currently has zero null-coordinate rows
    # (per the plan's RESEARCH), so this null-coordinate row is fabricated
    # to exercise the defensive skip path, not a real fixture.
    return {
        "OBJECTID_1": object_id,
        "ID": "9999",
        "DESCRIPT": "synthetic test row",
        "COUNTY": "Marion",
        "HIGHWAY": "I-75",
        "DIRECTION": "N",
        "LATITUDE": latitude,
        "LONGITUDE": longitude,
        "TIMESTAMP": "07/20/2026 8:09:58 PM",
        "IMAGE": "https://images-dis.divas.cloud/DGI/chan-9999_h.jpg",
    }


def test_fetch_listing_skips_null_latitude_row() -> None:
    rows = [*SAMPLE_ROWS, _synthetic_row(9001, None, -82.0)]

    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": len(rows)}
        return 200, {"features": [_feature(r) for r in rows]}

    with fake_arcgis_server(responder) as base_url:
        listing = fl511.fetch_listing(base_url=base_url, timeout=5.0)

    assert len(listing.cameras) == len(SAMPLE_ROWS)
    assert {c.object_id for c in listing.cameras} == {1, 2, 428, 429, 1789}
    assert len(listing.skipped) == 1
    assert listing.skipped[0].object_id == 9001
    assert listing.skipped[0].reason == "invalid_coordinates"


def test_fetch_listing_skips_null_longitude_row() -> None:
    rows = [*SAMPLE_ROWS, _synthetic_row(9002, 29.0, None)]

    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": len(rows)}
        return 200, {"features": [_feature(r) for r in rows]}

    with fake_arcgis_server(responder) as base_url:
        listing = fl511.fetch_listing(base_url=base_url, timeout=5.0)

    assert len(listing.cameras) == len(SAMPLE_ROWS)
    assert len(listing.skipped) == 1
    assert listing.skipped[0].object_id == 9002
    assert listing.skipped[0].reason == "invalid_coordinates"


def test_duplicate_source_id_both_survive_as_distinct_cameras() -> None:
    def responder(params: dict[str, list[str]]) -> tuple[int, dict]:
        if params.get("returnCountOnly") == ["true"]:
            return 200, {"count": len(SAMPLE_ROWS)}
        return 200, {"features": [_feature(r) for r in SAMPLE_ROWS]}

    with fake_arcgis_server(responder) as base_url:
        cameras = fl511.fetch_cameras(base_url=base_url, timeout=5.0)

    dupes = [c for c in cameras if c.source_id == "1032"]
    assert len(dupes) == 2
    assert {c.object_id for c in dupes} == {428, 1789}
    assert {c.county for c in dupes} == {"Miami-Dade", "Broward"}


# --- _request_json: raw loopback sockets exercising transport failures --------------------


@contextmanager
def _raw_socket_server(handle: Callable[[socket.socket], None]) -> Iterator[str]:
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
            handle(conn)
        finally:
            conn.close()

    thread = threading.Thread(target=serve_one, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}/layer"
    finally:
        thread.join()
        sock.close()


def test_truncated_body_raises_fl511error_from_incomplete_read() -> None:
    def handle(conn: socket.socket) -> None:
        conn.recv(4096)
        body = b'{"count": 1}'
        headers = (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Length: {len(body) + 100}\r\n"
            "Content-Type: application/json\r\n"
            "\r\n"
        ).encode()
        conn.sendall(headers + body)
        # Connection closes (EOF) here, short of the declared Content-Length.

    with (
        _raw_socket_server(handle) as base_url,
        pytest.raises(fl511.FL511Error) as exc_info,
    ):
        fl511.fetch_count(base_url=base_url, timeout=5.0)

    assert isinstance(exc_info.value.__cause__, http.client.IncompleteRead)


def test_read_timeout_raises_fl511error_from_timeout_error() -> None:
    release = threading.Event()

    def handle(conn: socket.socket) -> None:
        body = b'{"count": 1}'
        headers = (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Length: {len(body) + 100}\r\n"
            "Content-Type: application/json\r\n"
            "\r\n"
        ).encode()
        conn.recv(4096)
        conn.sendall(headers + body[:4])
        # Hold the connection open past the client's timeout, then release it
        # once the test has made its assertion so this thread doesn't hang.
        release.wait(timeout=5.0)

    try:
        with (
            _raw_socket_server(handle) as base_url,
            pytest.raises(fl511.FL511Error) as exc_info,
        ):
            fl511.fetch_count(base_url=base_url, timeout=0.2)
    finally:
        release.set()

    assert isinstance(exc_info.value.__cause__, TimeoutError)
