"""Replay harness for scoring a sequence of snapshots against the baseline.

This only replays an in-memory list of ``Snapshot`` objects through
``baseline.CameraBaselines`` and reports per-frame scores and status. It does
not know about hazard labels, storm dates, or recall/false-alarm metrics --
those require a labeled eval set (WAY-233+) and are out of scope here.

Limitations (see also ``baseline`` module docstring):
- Flagged frames are excluded from the baseline on purpose, so a permanent
  scene change is never absorbed and will keep flagging every subsequent
  frame until ``CameraBaselines.reset`` is called for that camera.
- Warmup frames (status ``"warmup"``) are assumed to be mostly normal scenes;
  they are always added to the baseline regardless of how they look.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .baseline import BaselineConfig, CameraBaselines, Snapshot

Status = Literal["warmup", "normal", "changed"]


@dataclass(frozen=True)
class FrameResult:
    """The outcome of scoring one snapshot."""

    camera_id: str
    captured_at: datetime
    score: float | None
    status: Status

    @property
    def flagged(self) -> bool:
        return self.status == "changed"


def evaluate_sequence(
    snapshots: Sequence[Snapshot], config: BaselineConfig | None = None
) -> list[FrameResult]:
    """Replay snapshots through a fresh baseline, in input order.

    Cameras may be interleaved freely. Each camera's own timestamps must be
    strictly increasing, or a ``ValueError`` is raised. Each frame is scored
    before it is added to the baseline, so a frame never influences its own
    score. Flagged frames are excluded from the baseline; warmup and normal
    frames are included.
    """
    if config is None:
        config = BaselineConfig()
    baselines = CameraBaselines(config=config)
    last_seen: dict[str, datetime] = {}
    results: list[FrameResult] = []

    for snapshot in snapshots:
        previous = last_seen.get(snapshot.camera_id)
        if previous is not None and snapshot.captured_at <= previous:
            raise ValueError(
                f"timestamps for camera {snapshot.camera_id!r} are not strictly "
                f"increasing: {snapshot.captured_at} after {previous}"
            )
        last_seen[snapshot.camera_id] = snapshot.captured_at

        score = baselines.score(snapshot)
        if score is None:
            status: Status = "warmup"
        elif score >= config.threshold:
            status = "changed"
        else:
            status = "normal"

        results.append(
            FrameResult(
                camera_id=snapshot.camera_id,
                captured_at=snapshot.captured_at,
                score=score,
                status=status,
            )
        )

        if status != "changed":
            baselines.update(snapshot)

    return results


def format_report(results: Iterable[FrameResult]) -> str:
    """Render results as newline-delimited JSON, one object per frame.

    Preserves input order. Warmup scores are emitted as ``null``.
    """
    lines = []
    for result in results:
        lines.append(
            json.dumps(
                {
                    "camera": result.camera_id,
                    "captured_at": result.captured_at.isoformat(),
                    "score": result.score,
                    "status": result.status,
                    "flagged": result.flagged,
                }
            )
        )
    return "\n".join(lines)
