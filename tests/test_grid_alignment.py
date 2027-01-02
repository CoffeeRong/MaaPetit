from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest

from maapetit.agent.action import grid_alignment as grid
from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps
from maapetit.agent.tree_chopping import vision


def paving(degrees, color=(176, 192, 173), height=720):
    frame = np.full((height, 1280, 3), (32, 146, 120), dtype=np.uint8)
    points = cv2.boxPoints(((0, 0), (560, 80), float(degrees))).astype(np.float32)
    points[:, 0] += 640
    points[:, 1] = height * 0.6 + points[:, 1] * 0.75
    cv2.fillConvexPoly(frame, np.rint(points).astype(np.int32), color)
    return frame


@pytest.mark.parametrize("degrees,color,height", [
    (12, (176, 192, 173), 720),
    (-9, (145, 184, 192), 800),
])
def test_grid_uses_upstream_controller_and_rechecks(degrees, color, height):
    runtime = Mock(stopped=False)
    runtime.capture.side_effect = lambda: paving(degrees, color, height)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal degrees
        assert dy == 0
        degrees -= dx / 8
        return True

    steps = parse_movement_steps({"movements": [["align_grid", "0"], ["forward", "cells:3"]]})
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(grid, "relative_camera", side_effect=rotate) as move:
        assert run_movement_steps(runtime, steps)
    assert move.called and abs(degrees) <= grid.YAW_ALIGN_TOL_DEG
    assert runtime.capture.call_count >= 3
    runtime.hold_key.assert_called_once_with("forward", 0.672)


@pytest.mark.parametrize("degrees", [-11, 0, 13])
def test_paving_only_matches_full_segmentation(degrees):
    frame = paving(degrees)
    path, chop, _ = vision.segment_tiles_and_canopy(frame, preset=grid._PAVING)
    expected = vision._grid_skew_from_masks(path, chop, True)
    assert expected is not None
    with patch.object(vision, "segment_tiles_and_canopy", side_effect=AssertionError):
        assert vision.estimate_grid_skew_deg(frame, grid._PAVING, require_road_edges=True) == expected


def test_paving_cache_reuses_identical_images_but_not_changed_capture_buffers():
    frame = paving(7)
    grid._PAVING_ANGLES.clear()
    with patch.object(grid, "estimate_grid_skew_deg", wraps=vision.estimate_grid_skew_deg) as measure:
        initial = grid.paving_angle(frame)
        assert initial is not None
        assert grid.paving_angle(frame.copy()) == initial
        frame.fill(0)
        assert grid.paving_angle(frame) is None
        assert measure.call_count == 2


def test_missing_grid_failed_input_and_expiry_block_movement():
    with pytest.raises(ValueError):
        parse_movement_steps({"movements": [["align_grid", "1"]]})
    steps = (("align_grid", 0.0), ("forward", 1.0))
    empty = np.zeros((720, 1280, 3), dtype=np.uint8)
    runtime = Mock(stopped=False)
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(grid, "relative_camera", return_value=False) as move:
        runtime.capture.side_effect = [empty, paving(0), empty, paving(10), paving(10)]
        assert not run_movement_steps(runtime, steps)
        assert not run_movement_steps(runtime, steps)
        move.assert_not_called()
        assert not run_movement_steps(runtime, steps)
        move.assert_called_once()
        assert not run_movement_steps(runtime, steps, expired=lambda: True)
    runtime.hold_key.assert_not_called()


def test_stalled_grid_does_not_repeat_pitch_during_yaw():
    runtime = Mock(stopped=False)
    runtime.capture.return_value = paving(12)
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(grid, "relative_camera", return_value=True) as move:
        assert not run_movement_steps(runtime, (("align_grid", 0.0),))
        assert move.called and all(c.args[2] == 0 for c in move.call_args_list)


def test_full_screen_paving_has_no_real_edges():
    runtime = Mock(stopped=False)
    runtime.capture.return_value = np.full((720, 1280, 3), (176, 192, 173), dtype=np.uint8)
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(grid, "relative_camera") as move:
        assert not run_movement_steps(runtime, (("align_grid", 0.0),))
        move.assert_not_called()
