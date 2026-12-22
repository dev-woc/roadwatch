"""Per-camera baseline and change-detection scoring.

Builds a rolling, time-of-day-aware "normal" baseline per camera and scores
new frames against it. There are no labels here: a high score only means a
frame's coarse brightness pattern looks unlike recent history for that
camera at that time of day. It does not mean flooding, debris, or any other
specific hazard.

Limitations:
- A permanent scene change (e.g. a new sign, a parked truck) is never
  absorbed into the baseline automatically, because flagged frames are not
  added to history. It will keep flagging every frame until ``reset`` is
  called for that camera. See ``eval_harness`` for where that exclusion is
  enforced.
- Warmup frames (the first ``min_history`` per bucket) are assumed to be
  mostly normal scenes. If a camera's warmup window is itself abnormal,
  later normal frames may be scored against a bad baseline.
- Feature extraction subtracts each frame's own median cell value, which
  cancels uniform brightness shifts (dawn/dusk, auto-exposure). That is
  intentional, but it also weakens the signal from a change that covers
  most of the frame, since such a change shifts the median along with it.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Hashable
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo

import numpy as np

_RGB_WEIGHTS = np.array([0.299, 0.587, 0.114], dtype=np.float64)


@dataclass(frozen=True)
class Snapshot:
    """A single camera frame.

    ``captured_at`` must be timezone-aware. ``image`` must be a non-empty
    ``uint8`` array shaped ``H x W`` (grayscale) or ``H x W x 3`` (RGB).
    """

    camera_id: str
    captured_at: datetime
    image: np.ndarray

    def __post_init__(self) -> None:
        if self.captured_at.tzinfo is None:
            raise ValueError("captured_at must be timezone-aware, not naive")
        image = self.image
        if not isinstance(image, np.ndarray):
            raise ValueError("image must be a numpy array")
        if image.dtype != np.uint8:
            raise ValueError(f"image must be uint8, got {image.dtype}")
        if image.size == 0:
            raise ValueError("image must not be empty")
        if image.ndim == 2:
            return
        if image.ndim == 3 and image.shape[2] == 3:
            return
        raise ValueError(f"image must be H x W or H x W x 3, got shape {image.shape}")


@dataclass(frozen=True)
class BaselineConfig:
    """Tunable knobs for baseline construction and scoring.

    All defaults below are uncalibrated engineering defaults chosen for a
    first working pipeline. They are not values tuned on real imagery, and
    should not be cited as validated thresholds.

    Cameras in Florida's Central-time area (the Panhandle) need
    ``timezone="America/Chicago"`` (or similar) instead of the default
    ``"America/New_York"`` -- otherwise their time-of-day buckets will be
    off by an hour.
    """

    timezone: str = "America/New_York"
    bucket_hours: int = 1
    window_size: int = 30
    min_history: int = 5
    grid: tuple[int, int] = (12, 16)
    sigma_floor: float = 2.0
    top_fraction: float = 0.05
    threshold: float = 6.0

    def __post_init__(self) -> None:
        if self.bucket_hours <= 0:
            raise ValueError(f"bucket_hours must be positive, got {self.bucket_hours}")
        if 24 % self.bucket_hours != 0:
            raise ValueError(f"bucket_hours must divide 24, got {self.bucket_hours}")
        if self.window_size <= 0:
            raise ValueError(f"window_size must be positive, got {self.window_size}")
        if self.min_history <= 0:
            raise ValueError(f"min_history must be positive, got {self.min_history}")
        if self.min_history > self.window_size:
            raise ValueError(
                f"min_history ({self.min_history}) must be <= window_size ({self.window_size})"
            )
        rows, cols = self.grid
        if rows <= 0 or cols <= 0:
            raise ValueError(f"grid dimensions must be positive, got {self.grid}")
        if self.sigma_floor <= 0:
            raise ValueError(f"sigma_floor must be positive, got {self.sigma_floor}")
        if not (0 < self.top_fraction <= 1):
            raise ValueError(f"top_fraction must be in (0, 1], got {self.top_fraction}")
        if self.threshold <= 0:
            raise ValueError(f"threshold must be positive, got {self.threshold}")
        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError(f"invalid timezone {self.timezone!r}: {exc}") from exc

    def zoneinfo(self) -> tzinfo:
        return ZoneInfo(self.timezone)


def _to_grayscale(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image.astype(np.float64)
    return image.astype(np.float64) @ _RGB_WEIGHTS


def _grid_features(image: np.ndarray, grid: tuple[int, int]) -> np.ndarray:
    """Average grayscale pixel values over a grid, median-centered.

    Handles image dimensions that don't divide evenly into the grid by
    using per-cell index boundaries (``np.array_split``-style) rather than
    requiring exact divisibility.
    """
    gray = _to_grayscale(image)
    height, width = gray.shape
    rows, cols = grid
    if height < rows or width < cols:
        raise ValueError(f"image shape {gray.shape} is smaller than grid {grid}")
    row_bounds = np.linspace(0, height, rows + 1).round().astype(int)
    col_bounds = np.linspace(0, width, cols + 1).round().astype(int)
    cells = np.empty((rows, cols), dtype=np.float64)
    for r in range(rows):
        r0, r1 = row_bounds[r], row_bounds[r + 1]
        for c in range(cols):
            c0, c1 = col_bounds[c], col_bounds[c + 1]
            cells[r, c] = gray[r0:r1, c0:c1].mean()
    cells -= np.median(cells)
    return cells


def _bucket_key(camera_id: str, captured_at: datetime, config: BaselineConfig) -> Hashable:
    local = captured_at.astimezone(config.zoneinfo())
    bucket = local.hour // config.bucket_hours
    return (camera_id, bucket)


@dataclass
class CameraBaselines:
    """Rolling per-camera, per-time-of-day-bucket feature history."""

    config: BaselineConfig = field(default_factory=BaselineConfig)
    _history: dict[Hashable, deque[np.ndarray]] = field(default_factory=dict, init=False)

    def _bucket(self, camera_id: str, captured_at: datetime) -> deque[np.ndarray]:
        key = _bucket_key(camera_id, captured_at, self.config)
        bucket = self._history.get(key)
        if bucket is None:
            bucket = deque(maxlen=self.config.window_size)
            self._history[key] = bucket
        return bucket

    def score(self, snapshot: Snapshot) -> float | None:
        """Score a frame against its camera/time-of-day bucket's history.

        Returns ``None`` if the bucket has fewer than ``min_history``
        frames. Never borrows history from another bucket or camera.
        """
        bucket = self._bucket(snapshot.camera_id, snapshot.captured_at)
        if len(bucket) < self.config.min_history:
            return None
        history = np.stack(bucket)
        features = _grid_features(snapshot.image, self.config.grid)
        median = np.median(history, axis=0)
        mad = np.median(np.abs(history - median), axis=0)
        sigma = np.maximum(1.4826 * mad, self.config.sigma_floor)
        deviation = np.abs(features - median) / sigma
        flat = deviation.ravel()
        top_n = max(1, math.ceil(self.config.top_fraction * flat.size))
        top_values = np.partition(flat, flat.size - top_n)[-top_n:]
        return float(top_values.mean())

    def update(self, snapshot: Snapshot) -> None:
        """Add a frame's features to its camera/time-of-day bucket."""
        bucket = self._bucket(snapshot.camera_id, snapshot.captured_at)
        bucket.append(_grid_features(snapshot.image, self.config.grid))

    def reset(self, camera_id: str) -> None:
        """Clear all history for one camera, e.g. after a known PTZ move."""
        for key in [key for key in self._history if key[0] == camera_id]:
            del self._history[key]
