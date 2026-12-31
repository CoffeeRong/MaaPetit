"""The camera can only pan when the thumb itself is at the upper stop."""
from types import SimpleNamespace

import numpy as np
import pytest

from maapetit.agent.navigation.stitch.zoom import confirm_maximum, zoom_fraction
from tests._map_hud import draw_zoom


def view(level: int):
    frame = np.full((720, 1280, 3), 80, np.uint8)
    draw_zoom(frame, level)
    return frame


@pytest.mark.parametrize("level", range(8))
def test_gold_near_the_rail_cannot_change_the_measured_step(level):
    frame = view(level)
    frame[241:253, 35:58] = (93, 199, 244)
    assert zoom_fraction(frame) == pytest.approx(level / 7, abs=.01)
    if level < 6:
        frame[247:257, 32:61] = (93, 199, 244)
        assert zoom_fraction(frame) == pytest.approx(level / 7, abs=.01)
    frame[245:405, 20:71] = 80
    frame[253:403, 35:58] = (93, 199, 244)
    assert zoom_fraction(frame) is None


@pytest.mark.parametrize("shift", (-8, 7))
def test_recenter_only_when_both_glyphs_agree(shift):
    frame = np.roll(view(7), shift, axis=1)
    x = 46 + shift
    frame[222:228, x-10:x+11] = 245
    frame[215:236, x-3:x+4] = 245
    assert zoom_fraction(frame) is None
    frame[434:440, x-8:x+9] = 245
    assert zoom_fraction(frame) == pytest.approx(1, abs=.01)


def test_reused_capture_buffer_cannot_fake_stability():
    frame = view(7)
    def capture():
        frame[:, 400:850] ^= 255
        return frame

    runtime = SimpleNamespace(stopped=False, capture=capture, sleep=lambda _: None)
    assert confirm_maximum(runtime, frame, lambda _: True) is None


def test_close_between_frames_stops_clicks_and_confirmation():
    runtime = SimpleNamespace(stopped=False, capture=lambda: view(7), sleep=lambda _: None)
    initial = view(7)
    assert confirm_maximum(runtime, initial, lambda f: f is initial) is None
