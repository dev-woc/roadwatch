"""Tests for the SQLite camera inventory store."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from roadwatch import inventory


def _camera(
    object_id: int, source_id: str = "1215", http_status: int = 200
) -> inventory.VerifiedCamera:
    return inventory.VerifiedCamera(
        object_id=object_id,
        source_id=source_id,
        location="I-75 @ MM 352 NB",
        county="Marion",
        latitude=29.18658,
        longitude=-82.180882,
        district=5,
        image_url=f"https://images-dis.divas.cloud/DGI/chan-{object_id}_h.jpg",
        last_checked_at=datetime.now(UTC),
        http_status=http_status,
        content_type="image/jpeg",
    )


def test_replace_inventory_writes_verified_cameras(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    count = inventory.replace_inventory([_camera(1), _camera(2)], db_path=db_path)
    assert count == 2

    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT object_id, status, http_status FROM cameras ORDER BY object_id"
    ).fetchall()
    conn.close()
    assert rows == [(1, "ok", 200), (2, "ok", 200)]


def test_duplicate_source_id_both_survive_distinct_object_ids(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    inventory.replace_inventory(
        [_camera(428, source_id="1032"), _camera(1789, source_id="1032")], db_path=db_path
    )

    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT object_id, source_id FROM cameras ORDER BY object_id").fetchall()
    conn.close()
    assert rows == [(428, "1032"), (1789, "1032")]


def test_replace_inventory_replaces_old_set_in_one_transaction(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    inventory.replace_inventory([_camera(1), _camera(2), _camera(3)], db_path=db_path)
    inventory.replace_inventory([_camera(4)], db_path=db_path)

    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT object_id FROM cameras ORDER BY object_id").fetchall()
    conn.close()
    assert rows == [(4,)]


def test_empty_cameras_raises_and_leaves_existing_inventory_untouched(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite3"
    inventory.replace_inventory([_camera(1), _camera(2)], db_path=db_path)

    with pytest.raises(ValueError):
        inventory.replace_inventory([], db_path=db_path)

    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT object_id FROM cameras ORDER BY object_id").fetchall()
    conn.close()
    assert rows == [(1,), (2,)]
