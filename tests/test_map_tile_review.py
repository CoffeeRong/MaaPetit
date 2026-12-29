"""A failed gesture has unknown displacement. A captured tile never issues input."""
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from maapetit.agent.action.island_map import _dump_debug_tiles
from maapetit.agent.navigation.controller import Win32ForegroundInput
from maapetit.agent.navigation._panorama_sweep import TileReview
from maapetit.agent.navigation._scan_views import ScanViews
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.map_session import _recover_map_entry
from maapetit.agent.navigation.scan_alignment import ScanAlignment
from maapetit.agent.navigation.seam_compositor import _has_lawn


def scene():
    raw = np.random.default_rng(28).integers(0, 255, (190, 400, 3), dtype=np.uint8)
    return raw[:, :280], raw[:, 120:]


def runtime():
    rt = Mock(stopped=False, focus_lost=False)
    rt.map_input_ready.return_value = True
    return rt


def test_held_mouse_blocks_a_retry_even_after_release_was_requested():
    device = Mock()
    device.user32.GetAsyncKeyState.side_effect = [0x8001, 1]
    assert not Win32ForegroundInput.map_drag_released(device)
    assert Win32ForegroundInput.map_drag_released(device)


@pytest.mark.parametrize("direction", [-1, 1])
def test_only_stable_improvement_replaces_a_blurred_tile(direction):
    a, b = scene()[::direction]
    rt = runtime()
    rt.capture.return_value = b
    review = TileReview(rt, lambda frame: frame, rt.capture)
    blurred = cv2.GaussianBlur(b, (41, 41), 10)
    assert review.select(a, blurred, (direction*120, 0), (3, 2)) is b
    assert review.summary() == {"recaptures": 2, "replaced": 1}
    assert review.select(a, b, (direction*120, 0), (3, 2)) is b
    assert rt.capture.call_count == 2
    rt.swipe.assert_not_called()


def test_unknown_displacement_and_scan_budget():
    a, b = scene()
    rt = runtime()
    review = TileReview(rt, lambda frame: frame, rt.capture)
    blank = np.zeros_like(b)
    rt.capture.side_effect = [b, a]
    assert review.select(a, blank, (120, 0), (1, 0)) is None
    rt.capture.side_effect = None
    rt.capture.return_value = blank
    for _ in range(28):
        assert review.select(a, blank, (120, 0), (1, 0)) is blank
    assert rt.capture.call_count == 24
    rt.swipe.assert_not_called()


def test_even_a_strong_match_needs_edges(monkeypatch):
    from maapetit.agent.navigation import _panorama_sweep as sweep
    a, b = scene()
    rt = runtime()
    rt.capture.return_value = b
    monkeypatch.setattr(sweep, "match_overlap", lambda *a, **k: (120, 0, .85))
    review = TileReview(rt, lambda frame: frame, rt.capture)
    blurred = cv2.GaussianBlur(b, (41, 41), 10)
    assert review.select(a, blurred, (120, 0), (0, 1)) is b
    assert review.summary()["replaced"] == 1


def test_wide_hud_gesture_is_converted_once_to_crop_pixels(monkeypatch):
    from maapetit.agent.navigation import _panorama_sweep as sweep
    match = Mock(return_value=(120, 0, .95))
    monkeypatch.setattr(sweep, "match_overlap", match)
    a, b = scene()
    review = TileReview(runtime(), lambda frame: frame, lambda: None, horizontal_scale=.75)
    assert review.select(b, a, (-90, 0), (3, 2)) is a
    assert match.call_args.args[2] == (6, 150, -18, 18)


@pytest.mark.parametrize("case,expected", [
    ("stationary", 3), ("moved", 1), ("drifting", 1), ("lost", 1), ("blank", 1), ("cancel", 0),
])
def test_retry_requires_foreground_and_two_original_views(case, expected):
    a, b = scene()
    rt = runtime()
    rt.stopped = case == "cancel"
    rt.swipe.return_value = False
    rt.map_input_ready.return_value = case != "lost"
    rt.capture.side_effect = [b if case == "moved" else a, b if case == "drifting" else a, a, a]
    review = TileReview(rt, lambda frame: frame, rt.capture)
    start = np.zeros_like(a) if case == "blank" else a
    assert review.drag(start, (640, 370, 640, 210), 320, .35) is None
    assert rt.swipe.call_count == expected


def test_failure_dumps_do_not_replace_one_another(tmp_path):
    a, b = scene()
    target = tmp_path / "_failed_island" / "debug_tiles"
    first, second = (Path(_dump_debug_tiles(target, [tile])) for tile in (a, b))
    assert first != second
    assert (first / "manifest.json").read_bytes() != (second / "manifest.json").read_bytes()


@pytest.mark.parametrize("case,attempts", [("lost", 2), ("shifted", 2), ("retry", 3)])
def test_west_anchor_shares_drag_safety_checks(tmp_path, monkeypatch, case, attempts):
    rt = runtime()
    view, moved = scene()
    rt.swipe.side_effect = [True, False, False]
    rt.map_input_ready.side_effect = [False] if case == "lost" else [True] * 4 + [False]
    rt.capture.side_effect = [view, moved if case == "shifted" else view, view]
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    monkeypatch.setattr("maapetit.agent.navigation._panorama_sweep.zoom_fraction", lambda *_: 1.)
    assert not cache.build_2d_grid_from_open_map(
        rt, view, auto_expand=True, max_zoom=True, plane_rect=np.eye(3),
    )
    assert rt.swipe.call_count == attempts
    total, _, failure = cache.stitch_diagnostics()
    assert total == 0 and "西缘" in failure


def test_failed_stitch_keeps_its_own_layout_for_replay(tmp_path, monkeypatch):
    from maapetit.agent.navigation import map_panorama

    rt = runtime()
    a, b = scene()
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    cache.meta = {"stitch_quality": {"cells": [[8, 8]]}, "scale": .02}
    layout = [(0, 0), (0, 1)]
    monkeypatch.setattr("maapetit.agent.navigation._panorama_sweep.zoom_fraction", lambda *_: 1.)
    monkeypatch.setattr(map_panorama, "sweep_2d_grid_adaptive",
                        lambda *_a, **_k: ([a, b], [], layout, 1, 2, 0, "physical_edge"))
    assert not cache.build_2d_grid_from_open_map(
        rt, a, anchor_nw=False, max_zoom=True, auto_expand=True, plane_rect=np.eye(3), h_swipe_px=380,
    )
    manifest = cache.scan_manifest()
    assert "stitch_quality" not in manifest and cache.meta["scale"] == .02
    assert manifest["failed_scan"]["step_px"] == [380, 160]
    assert manifest["failed_scan"]["cells"] == layout
    assert manifest["H_rect"] == np.eye(3).tolist()


def test_two_distinct_camera_origins_required_for_cross_check():
    a, b = scene()
    shifts = (0, 1, 120)
    matrices = {str(i): [[1, 0, x], [0, 1, 0], [0, 0, 1]] for i, x in enumerate(shifts)}
    views = ScanViews([a, a, b], {"scale": 1., "H_rect": np.eye(3), "tile_transforms": matrices})
    alignment = ScanAlignment.restore({"scan_alignment": {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [400, 190], "source": [400, 190], "cell_px": 16, "beach_iou": .95,
    }}, 400, 190)
    assert alignment
    first, second = views.patches(alignment, 190, 80, 32)
    np.testing.assert_array_equal(first, second)
    assert not list(views.patches(alignment, 2, 2, 32))


def test_lawn_screen_separates_snow_and_green_ground():
    snow = np.full((160, 160, 3), 245, np.uint8)
    snow[50:80, 50:80] = (60, 155, 60)
    assert not _has_lawn([snow])
    assert _has_lawn([snow[50:80, 50:80]])


@pytest.mark.parametrize("secondary,focus,count", [(False, True, 0), (True, False, 0), (True, True, 3)])
def test_navigation_escape_only_on_a_confirmed_phone(secondary, focus, count):
    rt = runtime()
    rt.map_input_ready.return_value = focus
    def read(patterns, **kwargs):
        if "地图" in patterns or ("相机" in patterns and secondary):
            return object()
        return None
    rt.find_text.side_effect = read
    rt.capture.return_value = scene()[0]
    assert _recover_map_entry(rt, rt.capture(), lambda *_: False, 3, phone_only=True) == (None, False)
    assert rt.press_key.call_count == count

def test_cross_row_support_avoids_static_recapture(monkeypatch):
    a, b = scene()
    rt = runtime()
    match = Mock(side_effect=[(120., 0., .51), (1., 85., .84)])
    monkeypatch.setattr("maapetit.agent.navigation._panorama_sweep.match_overlap", match)
    review = TileReview(rt, lambda f: f, rt.capture, row_step=90)
    assert review.select(a, b, (120, 0), (2, 3), a) is b
    rt.capture.assert_not_called()
    assert match.call_count == 2

@pytest.mark.parametrize("outcome", ["stronger", "conflict", "drift", "coverage", "lost_link"])
def test_replacement_must_preserve_whole_grid_and_debug_tiles(outcome):
    from maapetit.agent.navigation._panorama_planar import GridAlignmentError

    original, fresh = scene()
    review = TileReview(runtime(), lambda frame: frame, lambda: None)
    review.remember_original(0, original)
    strips = [fresh]

    def render(views, tails):
        candidate = views[0] is fresh
        if candidate and outcome == "conflict":
            raise GridAlignmentError("row conflict")
        quality = dict(row_support=[7 if candidate and outcome == "lost_link" else 8],
                       residual_median_px=.8 if candidate else 1.,
                       residual_max_px=9 if candidate and outcome == "drift" else 7.,
                       retained=.90 if candidate and outcome == "coverage" else .95)
        return views[0], {"valid_edge_count": 215, "stitch_quality": quality}

    image, _, _ = review.stitch(strips, None, render)
    assert image is strips[0]
    assert np.array_equal(image, fresh if outcome == "stronger" else original)


@pytest.mark.parametrize("horizontal", [.12, .38, .44])
def test_clear_tile_with_an_independent_row_needs_no_duplicate_exposure(monkeypatch, horizontal):
    a, b = scene()
    rt = runtime()
    match = Mock(side_effect=[(120., 0., horizontal), (1., 85., .85)])
    monkeypatch.setattr("maapetit.agent.navigation._panorama_sweep.match_overlap", match)
    review = TileReview(rt, lambda f: f, rt.capture, row_step=90)
    assert review.select(a, b, (120, 0), (3, 2), a) is b
    assert review.summary()["replaced"] == 0
    rt.capture.assert_not_called()


def test_identical_recapture_is_not_scored_as_independent_support(monkeypatch):
    a, b = scene()
    rt = runtime()
    rt.capture.return_value = b.copy()
    match = Mock(return_value=(120., 0., .30))
    monkeypatch.setattr("maapetit.agent.navigation._panorama_sweep.match_overlap", match)
    review = TileReview(rt, lambda f: f, rt.capture)
    assert review.select(a, b, (120, 0), (0, 1)) is b
    assert match.call_count == 1
    assert review.summary() == {"recaptures": 1, "replaced": 0}
