"""The grid can define perspective without determining which grid cell we saw."""
import cv2
import numpy as np
import pytest

from maapetit.agent.action._flat_wasd import capture_wasd
from maapetit.agent.navigation.flat_step import probe_steps
from maapetit.agent.navigation.stitch import correlation
from tests.test_bundle_stitcher_bpp import _FakeScrollMapRuntime, _make_textured_island


@pytest.mark.parametrize("direction", (-1, 1))
@pytest.mark.parametrize("leaf", (0, 1))
def test_extended_match_requires_independent_closure(direction, leaf):
    from maapetit.agent.navigation.stitch.lattice import supported_step

    # The fitted residual of any dangling edge is zero, even for a wrong peak.
    graph = [{3}, {2}, {1, 4}, {0, 4}, {2, 3}]
    starts = np.array([0., 105., 250.]) * direction
    measured = [(103. * direction, 0., .4), (145. * direction, 0., .8)]
    if leaf:
        graph[:3] = [{1, 3}, {0}, {4}]
    assert supported_step(1-leaf, [0, 1, 2], measured, graph, starts, 7.)
    starts[1] += 32
    assert not supported_step(1-leaf, [0, 1, 2], measured, graph, starts, 7.)
    starts[1] -= 32
    measured[leaf] = (measured[leaf][0], 0., .01)
    assert not supported_step(1-leaf, [0, 1, 2], measured, graph, starts, 7.)
    assert not supported_step(0, [0, 1], measured[:1], [{1}, {0}], starts, 7.)


def _sweep(width, fraction, mode):
    height = round(.44 * width)
    rng = np.random.default_rng(width)
    dx = round(width * fraction)
    scene = cv2.GaussianBlur(rng.integers(0, 255, (height, 3*width), np.uint8), (5, 5), 1.)
    if mode == "periodic":
        scene = scene[:, np.arange(3*width) % 31]
    frames = []
    for i in range(3):
        x = dx * i
        frame = scene[:, x:x+width].copy()
        if mode == "isolated":
            frame[height//4:] = 170
        if mode == "disagree":
            frame[height//2:] = scene[height//2:, x//2:x//2+width]
        if mode == "one" and i == 2:
            frame[:] = 170
        # The left strip may contain just a reflection or a stationary fog bank.
        frame[:, :round(.19*width)] = 170
        frames.append(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR))
    mask = np.full((height, width), 255, np.uint8)
    if mode == "cover":
        mask[:, width//2:] = 0
    return frames, mask, dx


@pytest.mark.parametrize("width", [620, 924, 1248])
@pytest.mark.parametrize("amount", [.46, .51, .58])
def test_moving_texture_outside_the_first_probe_can_recover_two_steps(width, amount):
    frames, valid, dx = _sweep(width, amount, "coast")
    original = [frame.copy() for frame in frames]
    adjusted = probe_steps(frames, valid, (.16, .14))
    assert all(np.array_equal(a, b) for a, b in zip(frames, original))
    assert adjusted is not None
    assert .18 < dx * adjusted[0] / (.16*width) < .42
    assert 0 < dx * adjusted[1] / (.16*valid.shape[0]) < .57


@pytest.mark.parametrize("mode", ["periodic", "disagree", "isolated", "one", "reverse", "cover"])
def test_an_unmeasured_prefix_cannot_create_a_step_from_grid_period_or_hud(mode):
    for width in (620, 1008):
        frames, valid, _ = _sweep(width, .525, mode)
        if mode == "reverse":
            frames.reverse()
        assert probe_steps(frames, valid, (.16, .14)) is None


@pytest.mark.parametrize("width", [620, 924, 1248])
@pytest.mark.parametrize("direction", [-1, 1])
def test_clipped_overlap_needs_a_unique_reciprocal_peak_and_independent_support(width, direction):
    limit = int(.42*width)
    for mode in ("coast", "isolated", "disagree", "cover", "periodic", "reverse"):
        frames, mask, dx = _sweep(width, .445, mode)
        west, east = (correlation.contrast(im) for im in frames[:2])
        if mode == "reverse":
            west, east = east, west
        pair = (west, east) if direction > 0 else (east, west)
        result = correlation.clipped_shift(*pair, mask, direction)
        if mode != "coast":
            assert result is None
        else:
            assert result and abs(result[0] - direction*dx) <= 2
            assert limit < abs(result[0]) < width/2


@pytest.mark.parametrize("fraction", [.28, .515, .62])
def test_outside_window_recovery_never_crosses_half_width_or_explains_a_normal_stroke(fraction):
    frames, valid, _ = _sweep(920, fraction, "normal")
    west, east = (correlation.contrast(im) for im in frames[:2])
    assert correlation.clipped_shift(west, east, valid, 1) is None


@pytest.mark.parametrize("width", [620, 1008])
def test_verified_nominal_motion_is_distinct_from_a_missing_measurement(width):
    frames, valid, _ = _sweep(width, .32, "normal")
    pulses = (.16, .14)
    assert probe_steps(frames, valid, pulses) == pulses
    assert probe_steps(frames, np.zeros_like(valid), pulses) is None


@pytest.mark.parametrize("scale", [2.9, 3.2])
def test_camera_that_ignores_shorter_pulses_cannot_consume_the_remaining_rows(tmp_path, scale):
    class FixedStep(_FakeScrollMapRuntime):
        def hold_key(self, key, seconds):
            if key in ("left", "right") and seconds < .3:
                seconds = scale * .16
            return super().hold_key(key, seconds)

    runtime = FixedStep(_make_textured_island(3020, 1980, seed=72))
    stages, taken = [], []
    result = capture_wasd(runtime, on_capture=lambda r, c: taken.append((r, c)),
                          on_stage=stages.append, failed_tiles=tmp_path)
    assert not result and stages.count("reanchoring") == 1
    assert {r for r, _ in taken} <= {0, -1}
    assert len(set(taken)) == len(taken) == len(list(tmp_path.glob("*.png")))


def test_late_vertical_conflict_cannot_buy_a_second_return_to_the_corner(tmp_path):
    class TwoFaults(_FakeScrollMapRuntime):
        def hold_key(self, key, seconds):
            if key == "forward":
                seconds = .32
            elif key in ("left", "right"):
                seconds *= 3
            return super().hold_key(key, seconds)

    stages, taken = [], []
    runtime = TwoFaults(_make_textured_island(2830, 1850, seed=81))
    assert not capture_wasd(runtime, on_stage=stages.append, on_capture=lambda *p: taken.append(p),
                            failed_tiles=tmp_path)
    assert stages.count("reanchoring") == 1
    assert {r for r, _ in taken} == {0}
    assert len(list(tmp_path.glob("*.png"))) == len(taken)
    assert any("纵向" in msg and "保留" in msg for msg in runtime.logs)


@pytest.mark.parametrize("accept", [True, False])
def test_unmeasured_prefix_uses_real_two_row_evidence_once(monkeypatch, tmp_path, accept):
    from maapetit.agent.action import _flat_wasd as capture

    calls, turns = [], []

    def probe(tiles, *args, **kwargs):
        calls.append(len(tiles))
        return None

    check = capture.check_first_turn

    def validate(rows, **kwargs):
        turns.append(sum(map(len, rows)))
        if not accept:
            raise ValueError("No vertical support")
        check(rows, **kwargs)

    monkeypatch.setattr(capture, "probe_steps", probe)
    monkeypatch.setattr(capture, "check_first_turn", validate)
    runtime = _FakeScrollMapRuntime(_make_textured_island(1920, 1220, seed=99))
    rows = capture_wasd(runtime, failed_tiles=tmp_path)
    assert calls == [3] and len(turns) == 1
    assert bool(rows) == accept
    assert len(list(tmp_path.glob("*.png"))) == (0 if accept else turns[0])


def test_shortened_sweep_does_not_pay_for_a_second_probe(monkeypatch):
    from maapetit.agent.action import _flat_wasd as capture

    class FastCamera(_FakeScrollMapRuntime):
        def hold_key(self, key, seconds):
            return super().hold_key(key, seconds * 3)

    probe = capture.probe_steps
    calls = []

    def count(*args, **kwargs):
        calls.append(1)
        return probe(*args, **kwargs)

    monkeypatch.setattr(capture, "probe_steps", count)
    rt = FastCamera(_make_textured_island(2750, 1430, seed=409))
    assert capture_wasd(rt)
    assert len(calls) == 1


@pytest.mark.parametrize("fraction", [.38, .64, .78])
@pytest.mark.parametrize("scene", ["texture", "stripes", "repeating", "drift", "partial"])
def test_vertical_grid_does_not_override_the_motion_of_faint_detail(fraction, scene):
    from maapetit.agent.navigation.flat_step import probe_vertical

    for h, w in ((320, 748), (477, 1082)):
        dy = round(fraction*h)
        signal = np.random.default_rng(h).integers(98, 102, (2*h, w), np.uint8)
        if scene == "stripes":
            signal[:] = 100
        elif scene == "repeating":
            signal = signal[np.arange(2*h) % 17].copy()
        elif scene == "partial":
            signal[:, w//6:] = 100
        signal[:, 5::23] = 220
        world = cv2.cvtColor(signal, cv2.COLOR_GRAY2BGR)
        before, after = world[dy:dy+h], world[:h].copy()
        if scene == "drift":
            after[:, w//2:] = world[dy//3:dy//3+h, w//2:]
        pulse = probe_vertical(before, after, None, .14)
        if scene != "texture":
            assert pulse is None
        elif fraction < .57:
            assert pulse == .14
        else:
            assert pulse and .4*h < dy*pulse/.14 < .5*h


def test_unwarped_tiles_are_borrowed_only_during_matching(monkeypatch):
    from maapetit.agent.navigation import bundle_stitcher as bundle

    scene = _make_textured_island(1210, 650, seed=912)
    rows = [[scene[y:y+420, x:x+740] for x in cols]
            for y, cols in [(175, [0, 230, 460]), (0, [460, 230, 0])]]
    monkeypatch.setattr(bundle.GridObservations, "estimate", lambda *args: (370., 0.))
    raw = [tile for row in rows for tile in row]
    for tile in raw:
        tile.flags.writeable = False
    exported, _ = bundle.rectify_tiles(raw)
    assert all(not np.shares_memory(a, b) for a, b in zip(raw, exported))
    seen = []
    extract = bundle.extract_features

    def record(tile):
        seen.append(np.shares_memory(tile, scene))
        return extract(tile)

    monkeypatch.setattr(bundle, "extract_features", record)
    photo, mask, _ = bundle.stitch_serpentine_rows(rows)
    assert seen and all(seen) and not np.shares_memory(scene, photo)
    assert mask.shape == photo.shape[:2]


@pytest.mark.parametrize("shift", [.28, .51, .62, 0])
def test_a_valid_turn_alone_cannot_certify_a_missing_horizontal_sweep(shift):
    from maapetit.agent.navigation.bundle_stitcher import check_first_turn, stitch_serpentine_rows

    # Both rows revisit exactly the same x positions, so every column can
    # agree vertically even if *no* adjacent pair overlaps in the search band.
    for h, w in [(300, 645), (337, 784)]:
        rng = np.random.default_rng(w + h)
        world = cv2.cvtColor(rng.integers(0, 245, (2*h, 4*w), np.uint8), cv2.COLOR_GRAY2BGR)
        dx = round(shift*w)
        rows = [[world[y:y+h, i*dx:i*dx+w] for i in cols]
                for y, cols in [(h//3, range(5)), (0, reversed(range(5)))]]
        if 0 < shift <= .42:
            check_first_turn(rows, phase_response_min=.52, tile_valid_mask=None)
        else:
            with pytest.raises(ValueError):
                check_first_turn(rows, phase_response_min=.52, tile_valid_mask=None)
            with pytest.raises(ValueError):
                stitch_serpentine_rows(rows)


@pytest.mark.parametrize("blocked", ["right", "forward"])
def test_a_frozen_axis_cannot_certify_an_entire_island(tmp_path, blocked):
    class BlockedCamera(_FakeScrollMapRuntime):
        def hold_key(self, key, seconds):
            return True if key == blocked else super().hold_key(key, seconds)

    camera = BlockedCamera(_make_textured_island(2600, 1800, seed=91))
    seen = []
    rows = capture_wasd(camera, on_capture=lambda *xy: seen.append(xy), failed_tiles=tmp_path)
    assert not rows
    assert {r for r, _ in seen} == {0}
    assert len(list(tmp_path.glob("*.png"))) == len(seen)
    assert any("位移" in msg and "保留" in msg for msg in camera.logs)
