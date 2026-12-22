"""SQLite storage for the verified FL511 camera inventory.

Local file only -- no Postgres, no network. The schema lives entirely in
this module.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_DB_PATH = Path("data/camera_inventory.sqlite3")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
    object_id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    location TEXT,
    county TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    district INTEGER,
    image_url TEXT NOT NULL,
    last_checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    http_status INTEGER,
    content_type TEXT
)
"""

_INSERT = """
INSERT INTO cameras (
    object_id, source_id, location, county, latitude, longitude,
    district, image_url, last_checked_at, status, http_status, content_type
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?)
"""


@dataclass(frozen=True)
class VerifiedCamera:
    object_id: int
    source_id: str
    location: str | None
    county: str | None
    latitude: float
    longitude: float
    district: int | None
    image_url: str
    last_checked_at: datetime
    http_status: int
    content_type: str | None


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(_SCHEMA)
    return conn


def replace_inventory(cameras: Iterable[VerifiedCamera], db_path: Path = DEFAULT_DB_PATH) -> int:
    """Atomically replace the stored inventory with verified `cameras`.

    Raises ValueError and leaves any existing inventory untouched if
    `cameras` is empty, rather than deleting it.
    """
    rows = list(cameras)
    if not rows:
        raise ValueError("refusing to replace inventory with zero verified cameras")

    conn = _connect(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM cameras")
            conn.executemany(
                _INSERT,
                [
                    (
                        c.object_id,
                        c.source_id,
                        c.location,
                        c.county,
                        c.latitude,
                        c.longitude,
                        c.district,
                        c.image_url,
                        c.last_checked_at.isoformat(),
                        c.http_status,
                        c.content_type,
                    )
                    for c in rows
                ],
            )
        return len(rows)
    finally:
        conn.close()
