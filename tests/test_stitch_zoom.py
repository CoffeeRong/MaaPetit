"""The camera can only pan when the thumb itself is at the upper stop."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action import _flat_wasd as flat
from maapetit.agent.game_view import GameViewport, scales_of
from maapetit.agent.navigation.map_zoom import MAP_ZOOM_OUT_PT, MapZoomReader, click_zoom
from maapetit.agent.navigation.stitch.zoom import confirm_maximum, scan_zoom
from tests._map_hud import draw_zoom


def view(level: int):
    frame = np.full((720, 1280, 3), 80, np.uint8)
    draw_zoom(frame, level)
    return frame


@pytest.mark.parametrize("level", range(8))
def test_gold_near_the_rail_cannot_change_the_measured_step(level):
    frame = view(level)
    frame[241:253, 35:58] = (93, 199, 244)
    assert MapZoomReader.estimate_zoom_fraction(frame, require_track=True) == pytest.approx(level / 7, abs=.01)
    if level < 6:
        frame[247:257, 32:61] = (93, 199, 244)
        assert MapZoomReader.estimate_zoom_fraction(frame, require_track=True) == pytest.approx(level / 7, abs=.01)
    frame[245:405, 20:71] = 80
    frame[253:403, 35:58] = (93, 199, 244)
    assert MapZoomReader.estimate_zoom_fraction(frame, require_track=True) is None


@pytest.mark.parametrize("shift", (-8, 7))
def test_recenter_only_when_both_glyphs_agree(shift):
    frame = np.roll(view(7), shift, axis=1)
    x = 46 + shift
    frame[222:228, x-10:x+11] = 245
    frame[215:236, x-3:x+4] = 245
    assert MapZoomReader.estimate_zoom_fraction(frame, require_track=True) is None
    frame[434:440, x-8:x+9] = 245
    assert MapZoomReader.estimate_zoom_fraction(frame, require_track=True) == pytest.approx(1, abs=.01)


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


@pytest.fixture(params=[(1920, 1200), (2560, 1600)])
def tall_map(request):
    """Normalized 16:10 map. The slider follows the centre, the grid toggle the top."""
    w, h = request.param
    runtime = SimpleNamespace(
        frame_viewport=GameViewport((w, h), 0, h), stopped=False, sleep=lambda _: None,
        level=7, grid=True, clicks=[], hold_key=lambda *_: True,
    )
    assert scales_of(runtime) == pytest.approx((1., .9))

    def capture():
        # Lay out the HUD in native pixels first. The scale follows the
        # width, and the left-hand rail stays vertically centred.
        base = np.roll(view(runtime.level), 7, axis=1)
        base[222:228, 43:64] = 245
        base[215:236, 50:57] = 245
        base[434:440, 45:62] = 245
        native = np.full((h, w, 3), 80, np.uint8)
        rail_height = w * 9 // 16
        top = (h - rail_height) // 2
        native[top:top+rail_height] = cv2.resize(base, (w, rail_height), interpolation=cv2.INTER_NEAREST)
        if runtime.grid:
            native[round(23*w/1280):round(58*w/1280), round(.865*w):round(.922*w)] = (40, 210, 245)
        return runtime.frame_viewport.normalize(native)

    def click(x, y, **kwargs):
        runtime.clicks.append((x, y))
        if x > 1100 and y == 36:
            runtime.grid = True
        elif x == 46 and abs(y - 238.5) <= .5:
            runtime.level = min(runtime.level + 1, 7)
        return True

    runtime.capture, runtime.click = capture, click
    return runtime


def test_tall_map_opens_grid_and_clicks_the_shifted_zoom_button(tall_map):
    tall_map.grid, tall_map.level = False, 6
    assert flat.prepare_map(tall_map)
    grid, zoom = tall_map.clicks
    assert grid == (1142, 36)
    assert zoom[0] == 46 and abs(zoom[1] - 238.5) <= .5


def test_tall_map_preconfirmed_grid_does_not_click_again(tall_map):
    assert flat.prepare_map(tall_map, zoom_clicks=0)
    tall_map.level = 6
    assert not flat.prepare_map(tall_map, zoom_clicks=0)
    assert not tall_map.clicks


def test_zoom_out_button_moves_towards_the_same_vertical_centre(tall_map):
    assert click_zoom(tall_map, MAP_ZOOM_OUT_PT, post_delay=0)
    assert tall_map.clicks == [(47, 431)]


def test_tall_map_checks_zoom_at_the_corner_and_after_each_move(tall_map):
    frame = tall_map.capture()
    assert flat._seek(tall_map, "down", frame, settle=0) is not None
    previous = np.zeros_like(flat._crop(frame))
    assert flat._advance(tall_map, "right", .16, 0, previous) is not None
    tall_map.level = 6
    assert flat._seek(tall_map, "left", frame, settle=0) is None
    with pytest.raises(flat._ScanInterrupted):
        flat._advance(tall_map, "right", .16, 0, previous)


def test_tall_map_scroll_reaches_maximum_without_fallback_taps(tall_map):
    tall_map.level = 3

    def scroll(x, y, *, steps, **kwargs):
        tall_map.level += steps
        return True

    tall_map.scroll = scroll
    assert flat.prepare_map(tall_map)
    assert tall_map.level == 7 and not tall_map.clicks


@pytest.mark.parametrize("level", range(8))
def test_all_tall_map_zoom_steps_have_the_same_scale_as_their_16_9_equivalents(tall_map, level):
    tall_map.level = level
    frame = tall_map.capture()
    assert scan_zoom(tall_map, frame).fraction == pytest.approx(level / 7, abs=.015)
    assert MapZoomReader().read(frame, vertical_scale=.9).fraction == pytest.approx(level / 7, abs=.015)


def test_passive_locator_can_read_a_dim_cap_but_a_scan_needs_the_track():
    frame = np.full((720, 1280, 3), 80, np.uint8)
    frame[253:266, 34:59] = (18, 102, 118)
    assert MapZoomReader().read(frame).fraction == pytest.approx(1, abs=.01)
    assert scan_zoom(SimpleNamespace(), frame).fraction is None
    frame[253:266, 34:59] = (93, 199, 244)
    assert scan_zoom(SimpleNamespace(), frame).fraction is None


def test_passive_locator_rejects_a_narrow_patch_without_a_track():
    frame = np.full((720, 1280, 3), 80, np.uint8)
    frame[363:373, 39:53] = (93, 199, 244)
    assert MapZoomReader.estimate_zoom_fraction(frame) is None


def test_a_short_interruption_in_the_cap_still_requires_shoulders(tall_map):
    frame = tall_map.capture()
    # In a vertically resized frame a highlight can divide the flat top
    # into two short bands with the original knob still visible below.
    frame[267:269, 37:71] = 225
    frame[272:282, 43:64] = (93, 199, 244)
    frame[272:280, 48:58] = (64, 154, 196)
    assert scan_zoom(tall_map, frame).at_maximum
    frame[264:400, 35:72] = 80
    frame[264:400, 42:65] = (93, 199, 244)
    frame[267:269, 42:65] = 225
    assert not scan_zoom(tall_map, frame).at_maximum


def test_ultrawide_anti_aliasing_does_not_advance_a_nearly_full_slider():
    viewport = GameViewport((3440, 1440), 0, 1440)
    runtime = SimpleNamespace(frame_viewport=viewport)
    frame = np.full((720, 1280, 3), 80, np.uint8)
    draw_zoom(frame, 7, scale=viewport.horizontal_scale)
    frame = np.roll(frame, 7, axis=0)
    # The first flat row starts at y=260. A partial row at y=259 would
    # just cross the maximum threshold if counted as a complete row.
    frame[259, 30:38] = (93, 199, 244)
    assert scan_zoom(runtime, frame).fraction == pytest.approx(.94247, abs=.001)
    assert not scan_zoom(runtime, frame).at_maximum
