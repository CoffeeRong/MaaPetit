"""Only independent, stable observations may replace the captured tile."""
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_sweep import TileReview


def scene():
    raw = np.random.default_rng(28).integers(0, 255, (190, 400, 3), dtype=np.uint8)
    return raw[:, :280], raw[:, 120:]


def runtime():
    rt = Mock(stopped=False, focus_lost=False)
    rt.map_input_ready.return_value = True
    return rt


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
