"""The grid can define perspective without determining which grid cell we saw."""
import cv2
import numpy as np
import pytest

from maapetit.agent.action._flat_wasd import capture_wasd
from maapetit.agent.navigation.flat_step import probe_steps
from tests.test_bundle_stitcher_bpp import _FakeScrollMapRuntime, _make_textured_island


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


@pytest.mark.parametrize("mode", ["periodic", "disagree", "isolated", "one", "reverse", "cover", "normal"])
def test_an_unmeasured_prefix_cannot_create_a_step_from_grid_period_or_hud(mode):
    for width in (620, 1008):
        frames, valid, _ = _sweep(width, .32 if mode == "normal" else .525, mode)
        if mode == "reverse":
            frames.reverse()
        assert probe_steps(frames, valid, (.16, .14)) is None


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
