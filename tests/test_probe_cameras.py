"""End-to-end tests for the probe_cameras CLI's `run()` core.

Both the FL511 listing and the camera image URLs are served by local
loopback http.server instances -- the tests/conftest.py socket guard fails
any test that reaches outside loopback.
"""

from __future__ import annotations

import http.server
import json
import sqlite3
import threading
import urllib.parse
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from roadwatch import inventory, probe_cameras


@contextmanager
def fake_arcgis_server(rows: list[dict]) -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            if params.get("returnCountOnly") == ["true"]:
                body_obj = {"count": len(rows)}
            else:
                body_obj = {"features": [{"attributes": r} for r in rows]}
            body = json.dumps(body_obj).encode()
            self.send_response(200)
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


@contextmanager
def fake_arcgis_error_server() -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps({"error": {"code": 400, "message": "boom"}}).encode()
            self.send_response(200)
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


@contextmanager
def fake_image_server(routes: dict[str, tuple[int, dict[str, str]]]) -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            spec = routes.get(self.path)
            if spec is None:
                self.send_response(404)
                self.end_headers()
                return
            status, headers = spec
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join()


def _row(object_id: int, source_id: str, county: str, image_url: str) -> dict:
    return {
        "OBJECTID_1": object_id,
        "ID": source_id,
        "DESCRIPT": f"camera {object_id}",
        "COUNTY": county,
        "HIGHWAY": "I-75",
        "DIRECTION": "N",
        "LATITUDE": 28.0,
        "LONGITUDE": -81.0,
        "TIMESTAMP": "07/20/2026 8:09:58 PM",
        "IMAGE": image_url,
    }


def test_mixed_miami_dade_results_keeps_200s_drops_404s(tmp_path: Path) -> None:
    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server(
                {
                    "/a.jpg": (200, {"Content-Type": "image/jpeg"}),
                    "/b.jpg": (404, {}),
                    "/c.jpg": (200, {"Content-Type": "image/jpeg"}),
                    "/d.jpg": (200, {"Content-Type": "text/html"}),
                }
            )
        )
        rows = [
            _row(1, "1001", "Miami-Dade", f"{image_base}/a.jpg"),
            _row(2, "1002", "Miami Dade", f"{image_base}/b.jpg"),
            _row(3, "1003", "Orange", f"{image_base}/c.jpg"),
            _row(4, "1004", "Orange", f"{image_base}/d.jpg"),
        ]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        db_path = tmp_path / "inventory.sqlite3"
        report_path = tmp_path / "report.json"
        exit_code = probe_cameras.run(
            db_path=db_path,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 0

    report = json.loads(report_path.read_text())
    assert report["listed"] == 4
    assert report["probed"] == 4
    assert report["verified"] == 2
    assert report["rejected"] == 2
    assert report["invalid_url"] == 0
    assert report["by_reason"] == {"http_404": 1, "wrong_content_type": 1}
    assert report["miami_dade"] == {"total": 2, "verified": 1}

    conn = sqlite3.connect(db_path)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {1, 3}


def test_failed_fetch_leaves_existing_inventory_untouched(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    report_path = tmp_path / "report.json"
    inventory.replace_inventory(
        [
            inventory.VerifiedCamera(
                object_id=99,
                source_id="9999",
                location="existing",
                county="Marion",
                latitude=1.0,
                longitude=2.0,
                district=5,
                image_url="https://images-dis.divas.cloud/DGI/chan-99_h.jpg",
                last_checked_at=datetime.now(UTC),
                http_status=200,
                content_type="image/jpeg",
            )
        ],
        db_path=db_path,
    )

    with fake_arcgis_error_server() as arcgis_url:
        exit_code = probe_cameras.run(
            db_path=db_path,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 1

    conn = sqlite3.connect(db_path)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {99}


def test_skipped_rows_are_reported_and_valid_cameras_still_probed(tmp_path: Path) -> None:
    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server({"/a.jpg": (200, {"Content-Type": "image/jpeg"})})
        )
        rows = [
            _row(1, "1001", "Marion", f"{image_base}/a.jpg"),
            {**_row(2, "1002", "Marion", f"{image_base}/a.jpg"), "LATITUDE": None},
        ]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        db_path = tmp_path / "inventory.sqlite3"
        report_path = tmp_path / "report.json"
        exit_code = probe_cameras.run(
            db_path=db_path,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 0

    report = json.loads(report_path.read_text())
    assert report["full_listing_count"] == 2
    assert report["listed"] == 1
    assert report["skipped"] == 1
    assert report["skipped_rows"] == [
        {
            "object_id": 2,
            "source_id": "1002",
            "county": "Marion",
            "image_url": f"{image_base}/a.jpg",
            "reason": "invalid_coordinates",
        }
    ]
    assert report["partial"] is False

    conn = sqlite3.connect(db_path)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {1}


def test_partial_run_without_output_protects_default_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    inventory.replace_inventory(
        [
            inventory.VerifiedCamera(
                object_id=99,
                source_id="9999",
                location="existing",
                county="Marion",
                latitude=1.0,
                longitude=2.0,
                district=5,
                image_url="https://images-dis.divas.cloud/DGI/chan-99_h.jpg",
                last_checked_at=datetime.now(UTC),
                http_status=200,
                content_type="image/jpeg",
            )
        ],
        db_path=inventory.DEFAULT_DB_PATH,
    )

    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server(
                {
                    "/a.jpg": (200, {"Content-Type": "image/jpeg"}),
                    "/b.jpg": (200, {"Content-Type": "image/jpeg"}),
                }
            )
        )
        rows = [
            _row(1, "1001", "Marion", f"{image_base}/a.jpg"),
            _row(2, "1002", "Marion", f"{image_base}/b.jpg"),
        ]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        report_path = tmp_path / "report.json"
        exit_code = probe_cameras.run(
            db_path=None,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            limit=1,
            base_url=arcgis_url,
        )

    assert exit_code == 0

    report = json.loads(report_path.read_text())
    assert report["partial"] is True
    assert report["verified"] == 1

    conn = sqlite3.connect(inventory.DEFAULT_DB_PATH)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {99}


def test_partial_run_with_explicit_output_writes_to_that_path(tmp_path: Path) -> None:
    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server(
                {
                    "/a.jpg": (200, {"Content-Type": "image/jpeg"}),
                    "/b.jpg": (200, {"Content-Type": "image/jpeg"}),
                }
            )
        )
        rows = [
            _row(1, "1001", "Marion", f"{image_base}/a.jpg"),
            _row(2, "1002", "Marion", f"{image_base}/b.jpg"),
        ]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        db_path = tmp_path / "explicit.sqlite3"
        report_path = tmp_path / "report.json"
        exit_code = probe_cameras.run(
            db_path=db_path,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            limit=1,
            base_url=arcgis_url,
        )

    assert exit_code == 0

    report = json.loads(report_path.read_text())
    assert report["partial"] is True

    conn = sqlite3.connect(db_path)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {1}


def test_full_run_without_output_writes_default_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server({"/a.jpg": (200, {"Content-Type": "image/jpeg"})})
        )
        rows = [_row(1, "1001", "Marion", f"{image_base}/a.jpg")]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        report_path = tmp_path / "report.json"
        exit_code = probe_cameras.run(
            db_path=None,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 0

    report = json.loads(report_path.read_text())
    assert report["partial"] is False

    conn = sqlite3.connect(inventory.DEFAULT_DB_PATH)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {1}


def test_partial_run_without_report_path_protects_default_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    existing_report_path = probe_cameras.DEFAULT_REPORT_PATH
    existing_report_path.parent.mkdir(parents=True, exist_ok=True)
    existing_report_path.write_text('{"existing": true}')
    existing_bytes = existing_report_path.read_bytes()

    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server(
                {
                    "/a.jpg": (200, {"Content-Type": "image/jpeg"}),
                    "/b.jpg": (200, {"Content-Type": "image/jpeg"}),
                }
            )
        )
        rows = [
            _row(1, "1001", "Marion", f"{image_base}/a.jpg"),
            _row(2, "1002", "Marion", f"{image_base}/b.jpg"),
        ]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        exit_code = probe_cameras.run(
            db_path=None,
            report_path=None,
            workers=4,
            timeout=2.0,
            limit=1,
            base_url=arcgis_url,
        )

    assert exit_code == 0
    assert existing_report_path.read_bytes() == existing_bytes

    partial_report = json.loads(probe_cameras.DEFAULT_PARTIAL_REPORT_PATH.read_text())
    assert partial_report["partial"] is True


def test_full_run_without_report_path_writes_default_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    with ExitStack() as stack:
        image_base = stack.enter_context(
            fake_image_server({"/a.jpg": (200, {"Content-Type": "image/jpeg"})})
        )
        rows = [_row(1, "1001", "Marion", f"{image_base}/a.jpg")]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        exit_code = probe_cameras.run(
            db_path=None,
            report_path=None,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 0
    report = json.loads(probe_cameras.DEFAULT_REPORT_PATH.read_text())
    assert report["partial"] is False
    assert report["verified"] == 1


def test_zero_verified_leaves_existing_inventory_untouched(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    report_path = tmp_path / "report.json"
    inventory.replace_inventory(
        [
            inventory.VerifiedCamera(
                object_id=99,
                source_id="9999",
                location="existing",
                county="Marion",
                latitude=1.0,
                longitude=2.0,
                district=5,
                image_url="https://images-dis.divas.cloud/DGI/chan-99_h.jpg",
                last_checked_at=datetime.now(UTC),
                http_status=200,
                content_type="image/jpeg",
            )
        ],
        db_path=db_path,
    )

    with ExitStack() as stack:
        image_base = stack.enter_context(fake_image_server({"/a.jpg": (404, {})}))
        rows = [_row(1, "1001", "Marion", f"{image_base}/a.jpg")]
        arcgis_url = stack.enter_context(fake_arcgis_server(rows))

        exit_code = probe_cameras.run(
            db_path=db_path,
            report_path=report_path,
            workers=4,
            timeout=2.0,
            base_url=arcgis_url,
        )

    assert exit_code == 1

    report = json.loads(report_path.read_text())
    assert report["verified"] == 0
    assert report["rejected"] == 1

    conn = sqlite3.connect(db_path)
    object_ids = {row[0] for row in conn.execute("SELECT object_id FROM cameras")}
    conn.close()
    assert object_ids == {99}
