import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from roadwatch.baseline import BaselineConfig, Snapshot
from roadwatch.eval_harness import evaluate_sequence, format_report
from synthetic import inject_change, make_frame

CONFIG = BaselineConfig(min_history=5, window_size=30)


def _daily_sequence(
    rng, camera_id="cam1", n=20, hour=8, start_day=0, variant="day", **frame_kwargs
):
    snaps = []
    for day in range(n):
        image = make_frame(rng, variant=variant, **frame_kwargs)
        captured_at = datetime(2026, 1, 1, hour, 0, tzinfo=UTC) + timedelta(days=start_day + day)
        snaps.append(Snapshot(camera_id=camera_id, captured_at=captured_at, image=image))
    return snaps


class TestMainCase:
    def test_injected_changes_are_exactly_flagged(self):
        rng = np.random.default_rng(100)
        snaps = _daily_sequence(rng, n=20)
        injected_indices = {10, 15}
        for idx in injected_indices:
            snaps[idx] = Snapshot(
                camera_id=snaps[idx].camera_id,
                captured_at=snaps[idx].captured_at,
                image=inject_change(make_frame(rng, variant="day"), rng),
            )

        results = evaluate_sequence(snaps, config=CONFIG)
        flagged_indices = {i for i, r in enumerate(results) if r.flagged}
        assert flagged_indices == injected_indices

        for idx in injected_indices:
            after = idx + 1
            if after < len(results):
                assert results[after].status != "warmup"
                assert not results[after].flagged


class TestNoChange:
    def test_unchanged_sequence_has_zero_flags(self):
        rng = np.random.default_rng(101)
        snaps = _daily_sequence(rng, n=25)
        results = evaluate_sequence(snaps, config=CONFIG)
        assert all(not r.flagged for r in results)
        for r in results[CONFIG.min_history :]:
            assert r.score is not None
            assert np.isfinite(r.score)


class TestWarmup:
    def test_first_min_history_frames_are_warmup(self):
        rng = np.random.default_rng(102)
        snaps = _daily_sequence(rng, n=10)
        results = evaluate_sequence(snaps, config=CONFIG)
        for r in results[: CONFIG.min_history]:
            assert r.score is None
            assert r.status == "warmup"
            assert not r.flagged
        for r in results[CONFIG.min_history :]:
            assert r.status != "warmup"


class TestTimeOfDay:
    def test_day_and_night_each_normal_in_own_bucket(self):
        rng = np.random.default_rng(103)
        day_snaps = _daily_sequence(rng, camera_id="cam1", n=15, hour=8, variant="day")
        night_snaps = _daily_sequence(
            rng, camera_id="cam1", n=15, hour=22, start_day=15, variant="night"
        )
        results = evaluate_sequence(day_snaps + night_snaps, config=CONFIG)
        day_results = results[:15]
        night_results = results[15:]
        assert all(not r.flagged for r in day_results[CONFIG.min_history :])
        assert all(not r.flagged for r in night_results[CONFIG.min_history :])

    def test_night_scene_in_day_bucket_is_flagged(self):
        rng = np.random.default_rng(104)
        day_snaps = _daily_sequence(rng, camera_id="cam1", n=15, hour=8, variant="day")
        intruder_image = make_frame(rng, variant="night")
        intruder = Snapshot(
            camera_id="cam1",
            captured_at=day_snaps[-1].captured_at + timedelta(days=1),
            image=intruder_image,
        )
        results = evaluate_sequence(day_snaps + [intruder], config=CONFIG)
        assert results[-1].status == "changed"
        assert results[-1].flagged


class TestIsolation:
    def test_second_camera_does_not_affect_first(self):
        rng = np.random.default_rng(105)
        cam1_snaps = _daily_sequence(rng, camera_id="cam1", n=15)
        solo_results = evaluate_sequence(cam1_snaps, config=CONFIG)

        rng2 = np.random.default_rng(105)
        cam1_again = _daily_sequence(rng2, camera_id="cam1", n=15)
        cam2_snaps = _daily_sequence(rng2, camera_id="cam2", n=15, hour=9)
        interleaved = []
        for a, b in zip(cam1_again, cam2_snaps, strict=True):
            interleaved.append(a)
            interleaved.append(b)
        interleaved_results = evaluate_sequence(interleaved, config=CONFIG)
        cam1_interleaved_results = [r for r in interleaved_results if r.camera_id == "cam1"]

        assert [r.score for r in solo_results] == [r.score for r in cam1_interleaved_results]
        assert [r.status for r in solo_results] == [r.status for r in cam1_interleaved_results]


class TestNoContamination:
    def test_flagged_frames_excluded_and_repeated_change_stays_flagged(self):
        rng = np.random.default_rng(106)
        snaps = _daily_sequence(rng, n=10)
        change_image_1 = inject_change(make_frame(rng, variant="day"), rng)
        change_image_2 = change_image_1.copy()
        snaps.append(
            Snapshot(
                camera_id="cam1",
                captured_at=snaps[-1].captured_at + timedelta(days=1),
                image=change_image_1,
            )
        )
        snaps.append(
            Snapshot(
                camera_id="cam1",
                captured_at=snaps[-1].captured_at + timedelta(days=1),
                image=change_image_2,
            )
        )
        results = evaluate_sequence(snaps, config=CONFIG)
        assert results[-2].flagged
        assert results[-1].flagged


class TestBrightness:
    def test_small_uniform_shift_not_flagged(self):
        rng = np.random.default_rng(107)
        snaps = _daily_sequence(rng, n=10, noise_sigma=1.0)
        brighter_image = make_frame(rng, variant="day", noise_sigma=1.0, brightness_offset=5.0)
        snaps.append(
            Snapshot(
                camera_id="cam1",
                captured_at=snaps[-1].captured_at + timedelta(days=1),
                image=brighter_image,
            )
        )
        results = evaluate_sequence(snaps, config=CONFIG)
        assert not results[-1].flagged


class TestValidation:
    def test_out_of_order_timestamps_raise(self):
        rng = np.random.default_rng(108)
        snaps = _daily_sequence(rng, n=5)
        snaps[1], snaps[2] = snaps[2], snaps[1]
        with pytest.raises(ValueError):
            evaluate_sequence(snaps, config=CONFIG)

    def test_duplicate_timestamps_raise(self):
        rng = np.random.default_rng(109)
        snaps = _daily_sequence(rng, n=3)
        duplicate = Snapshot(
            camera_id=snaps[0].camera_id,
            captured_at=snaps[0].captured_at,
            image=make_frame(rng),
        )
        with pytest.raises(ValueError):
            evaluate_sequence(snaps + [duplicate], config=CONFIG)

    def test_naive_timestamp_raises(self):
        with pytest.raises(ValueError):
            Snapshot(
                camera_id="cam1",
                captured_at=datetime(2026, 1, 1, 8, 0),
                image=make_frame(np.random.default_rng(110)),
            )

    def test_invalid_image_raises(self):
        with pytest.raises(ValueError):
            Snapshot(
                camera_id="cam1",
                captured_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
                image=np.zeros((10, 10), dtype=np.float64),
            )

    def test_invalid_config_raises(self):
        with pytest.raises(ValueError):
            BaselineConfig(bucket_hours=7)


class TestReport:
    def test_report_is_one_json_line_per_frame_in_order(self):
        rng = np.random.default_rng(111)
        snaps = _daily_sequence(rng, n=8)
        results = evaluate_sequence(snaps, config=CONFIG)
        report = format_report(results)
        lines = report.splitlines()
        assert len(lines) == len(results)
        for line, result in zip(lines, results, strict=True):
            parsed = json.loads(line)
            assert parsed["camera"] == result.camera_id
            assert parsed["status"] == result.status
            assert parsed["flagged"] == result.flagged
            if result.score is None:
                assert parsed["score"] is None
            else:
                assert parsed["score"] == pytest.approx(result.score)

    def test_warmup_scores_are_null_in_report(self):
        rng = np.random.default_rng(112)
        snaps = _daily_sequence(rng, n=3)
        results = evaluate_sequence(snaps, config=CONFIG)
        report = format_report(results)
        for line in report.splitlines():
            parsed = json.loads(line)
            if parsed["status"] == "warmup":
                assert parsed["score"] is None
