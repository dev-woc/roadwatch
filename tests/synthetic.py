"""Synthetic frame generator for roadwatch tests.

These frames are synthetic geometric test fixtures built from a seeded
``numpy.random.default_rng``. They do not represent real flood, traffic, or
camera imagery, and must not be used to make or imply any claim about
real-world detection performance. No image files are committed anywhere --
everything here is generated in-memory at test time.
"""

from __future__ import annotations

import numpy as np

HEIGHT = 120
WIDTH = 160


def _base_scene(variant: str) -> np.ndarray:
    """A simple layered geometric scene: sky band, road band, markings.

    ``variant`` selects "day" or "night", which differ in *structure* (a
    lane stripe vs. headlight glow blobs), not just overall brightness, so
    tests can check that time-of-day bucketing responds to scene structure.
    """
    scene = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float64)
    horizon = HEIGHT // 3
    if variant == "day":
        scene[:horizon, :, :] = (135.0, 180.0, 235.0)
        scene[horizon:, :, :] = (90.0, 90.0, 95.0)
        stripe_y = horizon + (HEIGHT - horizon) // 2
        scene[stripe_y : stripe_y + 3, :, :] = (230.0, 230.0, 210.0)
    elif variant == "night":
        scene[:horizon, :, :] = (10.0, 10.0, 25.0)
        scene[horizon:, :, :] = (20.0, 20.0, 22.0)
        yy, xx = np.ogrid[:HEIGHT, :WIDTH]
        cy = horizon + (HEIGHT - horizon) // 2
        for cx in (WIDTH // 3, 2 * WIDTH // 3):
            glow = np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * 8.0**2)))
            scene += glow[:, :, None] * 150.0
    else:
        raise ValueError(f"unknown variant {variant!r}")
    return scene


def make_frame(
    rng: np.random.Generator,
    variant: str = "day",
    noise_sigma: float = 3.0,
    brightness_offset: float = 0.0,
) -> np.ndarray:
    """Build one synthetic uint8 RGB frame, HEIGHT x WIDTH x 3."""
    scene = _base_scene(variant) + brightness_offset
    scene = scene + rng.normal(0.0, noise_sigma, size=scene.shape)
    return np.clip(scene, 0, 255).astype(np.uint8)


def inject_change(
    frame: np.ndarray,
    rng: np.random.Generator,
    size: tuple[int, int] = (40, 50),
) -> np.ndarray:
    """Return a copy of ``frame`` with an obvious high-contrast rectangle.

    Simulates a localized scene change without claiming it represents any
    specific real hazard (flooding, debris, or otherwise). ``size`` is
    deliberately large relative to the default 12x16 scoring grid so the
    patch dominates several whole grid cells regardless of where it lands,
    rather than relying on a borderline pixel-value contrast.
    """
    height, width, _ = frame.shape
    rect_h, rect_w = size
    top = int(rng.integers(0, max(1, height - rect_h)))
    left = int(rng.integers(0, max(1, width - rect_w)))
    changed = frame.copy()
    changed[top : top + rect_h, left : left + rect_w, :] = (255, 255, 255)
    return changed
