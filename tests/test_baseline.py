from datetime import UTC, datetime

import numpy as np
import pytest

from roadwatch.baseline import BaselineConfig, CameraBaselines, Snapshot
from synthetic import HEIGHT, WIDTH, inject_change, make_frame


def _ts(hour: int = 8, day: int = 1) -> datetime:
    return datetime(2026, 1, day, hour, 0, tzinfo=UTC)


class TestSnapshotValidation:
    def test_naive_datetime_rejected(self):
        image = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
        with pytest.raises(ValueError):
            Snapshot(camera_id="cam1", captured_at=datetime(2026, 1, 1, 8, 0), image=image)

    def test_non_uint8_rejected(self):
        image = np.zeros((HEIGHT, WIDTH), dtype=np.float32)
        with pytest.raises(ValueError):
            Snapshot(camera_id="cam1", captured_at=_ts(), image=image)

    def test_empty_image_rejected(self):
        image = np.zeros((0, 0), dtype=np.uint8)
        with pytest.raises(ValueError):
            Snapshot(camera_id="cam1", captured_at=_ts(), image=image)

    def test_wrong_channel_count_rejected(self):
        image = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
        with pytest.raises(ValueError):
            Snapshot(camera_id="cam1", captured_at=_ts(), image=image)

    def test_wrong_ndim_rejected(self):
        image = np.zeros((HEIGHT, WIDTH, 3, 1), dtype=np.uint8)
        with pytest.raises(ValueError):
            Snapshot(camera_id="cam1", captured_at=_ts(), image=image)

    def test_grayscale_accepted(self):
        image = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
        Snapshot(camera_id="cam1", captured_at=_ts(), image=image)

    def test_rgb_accepted(self):
        image = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
        Snapshot(camera_id="cam1", captured_at=_ts(), image=image)


class TestBaselineConfigValidation:
    def test_defaults_are_valid(self):
        BaselineConfig()

    def test_bucket_hours_must_divide_24(self):
        with pytest.raises(ValueError):
            BaselineConfig(bucket_hours=5)

    def test_bucket_hours_must_be_positive(self):
        with pytest.raises(ValueError):
            BaselineConfig(bucket_hours=0)

    def test_min_history_must_not_exceed_window_size(self):
        with pytest.raises(ValueError):
            BaselineConfig(window_size=5, min_history=6)

    def test_min_history_must_be_positive(self):
        with pytest.raises(ValueError):
            BaselineConfig(min_history=0)

    def test_grid_dims_must_be_positive(self):
        with pytest.raises(ValueError):
            BaselineConfig(grid=(0, 16))

    def test_sigma_floor_must_be_positive(self):
        with pytest.raises(ValueError):
            BaselineConfig(sigma_floor=0)

    def test_top_fraction_must_be_in_range(self):
        with pytest.raises(ValueError):
            BaselineConfig(top_fraction=0)
        with pytest.raises(ValueError):
            BaselineConfig(top_fraction=1.5)

    def test_threshold_must_be_positive(self):
        with pytest.raises(ValueError):
            BaselineConfig(threshold=0)

    def test_invalid_timezone_rejected(self):
        with pytest.raises(ValueError):
            BaselineConfig(timezone="Not/A_Zone")


class TestCameraBaselines:
    def _make_snapshot(self, rng, camera_id="cam1", hour=8, day=1, variant="day"):
        image = make_frame(rng, variant=variant)
        return Snapshot(camera_id=camera_id, captured_at=_ts(hour, day), image=image)

    def test_score_none_during_warmup(self):
        rng = np.random.default_rng(0)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 5):
            snap = self._make_snapshot(rng, day=day)
            assert baselines.score(snap) is None
            baselines.update(snap)

    def test_score_available_after_min_history(self):
        rng = np.random.default_rng(1)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 6):
            snap = self._make_snapshot(rng, day=day)
            baselines.update(snap)
        probe = self._make_snapshot(rng, day=6)
        score = baselines.score(probe)
        assert score is not None
        assert np.isfinite(score)

    def test_rolling_window_never_exceeds_window_size(self):
        rng = np.random.default_rng(2)
        config = BaselineConfig(min_history=5, window_size=10)
        baselines = CameraBaselines(config=config)
        for day in range(1, 31):
            snap = self._make_snapshot(rng, day=(day % 28) + 1)
            baselines.update(snap)
        key = next(iter(baselines._history))
        assert len(baselines._history[key]) == config.window_size

    def test_oldest_frame_evicted_first(self):
        rng = np.random.default_rng(3)
        config = BaselineConfig(min_history=2, window_size=3)
        baselines = CameraBaselines(config=config)
        snaps = [self._make_snapshot(rng, day=d) for d in range(1, 5)]
        for snap in snaps[:3]:
            baselines.update(snap)
        key = next(iter(baselines._history))
        first_features = baselines._history[key][0]
        baselines.update(snaps[3])
        assert not np.array_equal(baselines._history[key][0], first_features)
        assert len(baselines._history[key]) == 3

    def test_isolation_between_cameras(self):
        rng = np.random.default_rng(4)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 6):
            baselines.update(self._make_snapshot(rng, camera_id="cam1", day=day))
        probe = self._make_snapshot(rng, camera_id="cam2", day=6)
        assert baselines.score(probe) is None

    def test_isolation_between_buckets(self):
        rng = np.random.default_rng(5)
        config = BaselineConfig(min_history=5, window_size=30, bucket_hours=1)
        baselines = CameraBaselines(config=config)
        for day in range(1, 6):
            baselines.update(self._make_snapshot(rng, hour=8, day=day))
        probe = self._make_snapshot(rng, hour=14, day=6)
        assert baselines.score(probe) is None

    def test_reset_clears_one_camera_only(self):
        rng = np.random.default_rng(6)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 6):
            baselines.update(self._make_snapshot(rng, camera_id="cam1", day=day))
            baselines.update(self._make_snapshot(rng, camera_id="cam2", day=day))
        baselines.reset("cam1")
        probe1 = self._make_snapshot(rng, camera_id="cam1", day=6)
        probe2 = self._make_snapshot(rng, camera_id="cam2", day=6)
        assert baselines.score(probe1) is None
        assert baselines.score(probe2) is not None

    def test_image_smaller_than_grid_raises(self):
        config = BaselineConfig(grid=(12, 16), min_history=1, window_size=5)
        baselines = CameraBaselines(config=config)
        tiny = np.zeros((5, 5), dtype=np.uint8)
        snap = Snapshot(camera_id="cam1", captured_at=_ts(), image=tiny)
        with pytest.raises(ValueError):
            baselines.update(snap)

    def test_injected_change_scores_higher_than_baseline(self):
        rng = np.random.default_rng(8)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 11):
            baselines.update(self._make_snapshot(rng, day=day))
        normal = self._make_snapshot(rng, day=11)
        normal_score = baselines.score(normal)

        changed_image = inject_change(make_frame(rng, variant="day"), rng)
        changed_snap = Snapshot(camera_id="cam1", captured_at=_ts(day=12), image=changed_image)
        changed_score = baselines.score(changed_snap)

        assert normal_score is not None
        assert changed_score is not None
        assert changed_score > normal_score

    def test_uniform_brightness_shift_not_strongly_scored(self):
        rng = np.random.default_rng(9)
        config = BaselineConfig(min_history=5, window_size=30)
        baselines = CameraBaselines(config=config)
        for day in range(1, 11):
            image = make_frame(rng, variant="day", noise_sigma=1.0)
            baselines.update(Snapshot(camera_id="cam1", captured_at=_ts(day=day), image=image))
        brighter = make_frame(rng, variant="day", noise_sigma=1.0, brightness_offset=5.0)
        snap = Snapshot(camera_id="cam1", captured_at=_ts(day=11), image=brighter)
        score = baselines.score(snap)
        assert score is not None
        assert score < config.threshold

    def test_timezone_bucketing_same_instant(self):
        config = BaselineConfig(timezone="America/New_York", bucket_hours=1, min_history=1)
        utc_time = datetime(2026, 7, 1, 16, 30, tzinfo=UTC)
        local_time = utc_time.astimezone(config.zoneinfo())
        assert local_time.hour != utc_time.hour

        rng = np.random.default_rng(10)
        image = make_frame(rng)
        snap_utc = Snapshot(camera_id="cam1", captured_at=utc_time, image=image)
        snap_local = Snapshot(camera_id="cam1", captured_at=local_time, image=image.copy())

        baselines = CameraBaselines(config=config)
        baselines.update(snap_utc)
        assert baselines.score(snap_local) is not None
