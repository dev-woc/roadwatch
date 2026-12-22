"""Fetch the FL511 traffic camera inventory from its ArcGIS FeatureServer.

Uses only the standard library (urllib) so `uv.lock` stays unchanged.

Layer: FL511 - Traffic Cameras, keyless, point geometry, WKID 4326.
maxRecordCount is 2000 and pagination is supported via resultOffset.
Confirmed live against the FeatureServer on 2026-12-22.
"""

from __future__ import annotations

import http.client
import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

LAYER_URL = (
    "https://services.arcgis.com/3wFbqsFPLeKqOlIK/arcgis/rest/services/"
    "FL511_Traffic_Cameras/FeatureServer/0"
)
PAGE_SIZE = 2000
USER_AGENT = "RoadWatch-FL511-Fetcher/0.1"
OUT_FIELDS = "OBJECTID_1,ID,DESCRIPT,COUNTY,HIGHWAY,DIRECTION,LATITUDE,LONGITUDE,TIMESTAMP,IMAGE"


class FL511Error(RuntimeError):
    """Raised on an ArcGIS error body, inconsistent paging/count data, or a
    transport failure (connection error, timeout, or truncated response)."""


@dataclass(frozen=True)
class Camera:
    object_id: int
    source_id: str
    description: str | None
    county: str | None
    highway: str | None
    direction: str | None
    latitude: float
    longitude: float
    timestamp: str | None
    image_url: str


@dataclass(frozen=True)
class SkippedRow:
    object_id: int
    source_id: str
    county: str | None
    image_url: str
    reason: str


@dataclass(frozen=True)
class CameraListing:
    cameras: list[Camera]
    skipped: list[SkippedRow]


def _request_json(url: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except (OSError, http.client.HTTPException) as exc:
        raise FL511Error(f"request to {url} failed: {exc}") from exc

    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise FL511Error(f"non-JSON response from {url}: {exc}") from exc

    # ArcGIS can return {"error": ...} with an HTTP 200 status.
    if isinstance(data, dict) and "error" in data:
        raise FL511Error(f"ArcGIS error response from {url}: {data['error']}")
    return data


def fetch_count(base_url: str = LAYER_URL, timeout: float = 30.0) -> int:
    query = urllib.parse.urlencode({"where": "1=1", "returnCountOnly": "true", "f": "json"})
    data = _request_json(f"{base_url}/query?{query}", timeout)
    if "count" not in data:
        raise FL511Error(f"unexpected count response: {data}")
    return int(data["count"])


def fetch_listing(base_url: str = LAYER_URL, timeout: float = 30.0) -> CameraListing:
    """Fetch every camera, paging by OBJECTID_1 until exhausted.

    Raises FL511Error on an ArcGIS error body, an empty page that claims
    more rows are available, or a final count mismatched against the
    independent `returnCountOnly` query (checked against cameras + skipped
    rows combined). A row with a missing, null, non-numeric or non-finite
    latitude or longitude is skipped rather than raising -- see
    `CameraListing.skipped`.
    """
    expected_count = fetch_count(base_url, timeout)
    cameras: list[Camera] = []
    skipped: list[SkippedRow] = []
    offset = 0

    while True:
        params = {
            "where": "1=1",
            "outFields": OUT_FIELDS,
            "orderByFields": "OBJECTID_1",
            "resultOffset": str(offset),
            "resultRecordCount": str(PAGE_SIZE),
            "outSR": "4326",
            "returnGeometry": "false",
            "f": "json",
        }
        query = urllib.parse.urlencode(params)
        data = _request_json(f"{base_url}/query?{query}", timeout)

        features = data.get("features")
        if features is None:
            raise FL511Error(f"response missing 'features': {data}")

        exceeded = bool(data.get("exceededTransferLimit", False))
        if not features:
            if exceeded:
                raise FL511Error("empty page claimed exceededTransferLimit")
            break

        for feature in features:
            attrs = feature["attributes"]
            latitude = _coerce_coordinate(attrs.get("LATITUDE"))
            longitude = _coerce_coordinate(attrs.get("LONGITUDE"))
            if latitude is None or longitude is None:
                skipped.append(
                    SkippedRow(
                        object_id=int(attrs["OBJECTID_1"]),
                        source_id=str(attrs["ID"]),
                        county=attrs.get("COUNTY"),
                        image_url=str(attrs["IMAGE"]),
                        reason="invalid_coordinates",
                    )
                )
                continue
            cameras.append(_camera_from_attributes(attrs, latitude, longitude))
        offset += len(features)

        if not exceeded:
            break

    fetched_count = len(cameras) + len(skipped)
    if fetched_count != expected_count:
        raise FL511Error(f"fetched {fetched_count} rows but count query reported {expected_count}")
    return CameraListing(cameras=cameras, skipped=skipped)


def fetch_cameras(base_url: str = LAYER_URL, timeout: float = 30.0) -> list[Camera]:
    """Thin wrapper over `fetch_listing` for callers that don't need skipped rows."""
    return fetch_listing(base_url, timeout).cameras


def _coerce_coordinate(value: Any) -> float | None:
    """Return `value` as a finite float, or None if missing/null/non-numeric/non-finite."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _camera_from_attributes(attrs: dict[str, Any], latitude: float, longitude: float) -> Camera:
    return Camera(
        object_id=int(attrs["OBJECTID_1"]),
        source_id=str(attrs["ID"]),
        description=attrs.get("DESCRIPT"),
        county=attrs.get("COUNTY"),
        highway=attrs.get("HIGHWAY"),
        direction=attrs.get("DIRECTION"),
        latitude=latitude,
        longitude=longitude,
        timestamp=attrs.get("TIMESTAMP"),
        image_url=str(attrs["IMAGE"]),
    )
