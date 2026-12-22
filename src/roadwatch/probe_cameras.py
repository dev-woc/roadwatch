"""FL511 camera inventory + health prober CLI.

Run with: uv run python -m roadwatch.probe_cameras
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from roadwatch import fl511, inventory, prober
from roadwatch.districts import get_district, normalize_county

DEFAULT_REPORT_PATH = Path("data/probe_report.json")
DEFAULT_PARTIAL_REPORT_PATH = Path("data/probe_report.partial.json")


def _is_miami_dade(county: str | None) -> bool:
    return bool(county) and normalize_county(county) == "miami dade"


def run(
    *,
    db_path: Path | None = None,
    report_path: Path | None = None,
    workers: int = prober.DEFAULT_WORKERS,
    timeout: float = prober.DEFAULT_TIMEOUT,
    limit: int | None = None,
    base_url: str = fl511.LAYER_URL,
) -> int:
    started_at = datetime.now(UTC)

    try:
        listing = fl511.fetch_listing(base_url=base_url)
    except fl511.FL511Error as exc:
        print(f"error: failed to fetch FL511 camera listing: {exc}", file=sys.stderr)
        return 1

    cameras = listing.cameras
    usable_count = len(cameras)
    full_listing_count = usable_count + len(listing.skipped)
    partial = limit is not None and limit < usable_count
    if report_path is None:
        report_path = DEFAULT_PARTIAL_REPORT_PATH if partial else DEFAULT_REPORT_PATH
    targets = cameras[:limit] if limit is not None else cameras
    by_id = {c.object_id: c for c in targets}

    results = prober.probe_cameras(
        [(c.object_id, c.image_url) for c in targets], workers=workers, timeout=timeout
    )

    verified: list[inventory.VerifiedCamera] = []
    rejected_cameras: list[dict] = []
    invalid_url_cameras: list[dict] = []
    reason_counts: dict[str, int] = {}
    miami_dade_total = 0
    miami_dade_verified = 0

    for result in results:
        camera = by_id[result.object_id]
        is_miami_dade = _is_miami_dade(camera.county)
        if is_miami_dade:
            miami_dade_total += 1

        if not result.attempted:
            invalid_url_cameras.append(
                {
                    "object_id": camera.object_id,
                    "source_id": camera.source_id,
                    "county": camera.county,
                    "image_url": camera.image_url,
                    "reason": result.reason,
                }
            )
            continue

        if result.status == "ok":
            verified.append(
                inventory.VerifiedCamera(
                    object_id=camera.object_id,
                    source_id=camera.source_id,
                    location=camera.description,
                    county=camera.county,
                    latitude=camera.latitude,
                    longitude=camera.longitude,
                    district=get_district(camera.county),
                    image_url=camera.image_url,
                    last_checked_at=result.checked_at,
                    http_status=result.http_status,
                    content_type=result.content_type,
                )
            )
            if is_miami_dade:
                miami_dade_verified += 1
        else:
            rejected_cameras.append(
                {
                    "object_id": camera.object_id,
                    "source_id": camera.source_id,
                    "county": camera.county,
                    "image_url": camera.image_url,
                    "reason": result.reason,
                }
            )
            reason_counts[result.reason] = reason_counts.get(result.reason, 0) + 1

    probed = len(verified) + len(rejected_cameras)
    finished_at = datetime.now(UTC)

    report = {
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "partial": partial,
        "full_listing_count": full_listing_count,
        "listed": len(targets),
        "probed": probed,
        "verified": len(verified),
        "rejected": len(rejected_cameras),
        "invalid_url": len(invalid_url_cameras),
        "skipped": len(listing.skipped),
        "by_reason": reason_counts,
        "miami_dade": {"total": miami_dade_total, "verified": miami_dade_verified},
        "rejected_cameras": rejected_cameras,
        "invalid_url_cameras": invalid_url_cameras,
        "skipped_rows": [
            {
                "object_id": row.object_id,
                "source_id": row.source_id,
                "county": row.county,
                "image_url": row.image_url,
                "reason": row.reason,
            }
            for row in listing.skipped
        ],
    }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))

    if not verified:
        print("error: zero cameras verified; inventory left unchanged", file=sys.stderr)
        return 1

    if partial and db_path is None:
        print(
            "notice: partial run (--limit) with no --output given; "
            "skipping the default inventory write to protect it",
            file=sys.stderr,
        )
        return 0

    resolved_db_path = inventory.DEFAULT_DB_PATH if db_path is None else db_path
    try:
        inventory.replace_inventory(verified, db_path=resolved_db_path)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FL511 camera inventory + health prober")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--workers", type=int, default=prober.DEFAULT_WORKERS)
    parser.add_argument("--timeout", type=float, default=prober.DEFAULT_TIMEOUT)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return run(
        db_path=args.output,
        report_path=args.report,
        workers=args.workers,
        timeout=args.timeout,
        limit=args.limit,
    )


if __name__ == "__main__":
    sys.exit(main())
