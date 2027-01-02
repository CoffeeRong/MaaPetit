"""Offline fixtures for the painted ladder-shaped camera reference."""
import math
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest

from maapetit.agent.action import white_line_alignment as align
from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps


def road(degrees: float, stems: int = 4, reverse: bool = False):
    y, x = np.indices((540, 960))
    dy = y - 370 - (x - 480) * math.tan(math.radians(degrees))
    white = np.abs(dy) <= 6
    for pos in [280, 380, 570, 670][:stems]:
        white |= (np.abs(x - pos) < 9) & (np.abs(dy) < 95) & (dy < 0 if reverse else dy > 0)
    image = np.full((540, 960, 3), (95, 55, 32), np.uint8)
    image[white] = (225, 185, 144)
    return image


@pytest.mark.parametrize("degrees", [-15, -5, 0, 4, 13])
def test_painted_stripe(degrees):
    assert align.stripe_angle(road(degrees)) == pytest.approx(degrees, abs=0.2)


def marking(angle, direction, kind="tee", height=540):
    frame = np.full((height, 960, 3), (95, 55, 32), np.uint8)
    x, y = 480, height // 2 + 54
    ink = (225, 185, 144)
    cv2.rectangle(frame, (x - 57, y - 6), (x + 57, y + 6), ink, -1)
    if kind != "bar":
        cv2.rectangle(frame, (x - 6, y - 55 if kind == "cross" else y), (x + 6, y + 55), ink, -1)
    matrix = cv2.getRotationMatrix2D((x, y), -angle - 90 * direction, 1)
    return cv2.warpAffine(frame, matrix, (960, height), borderMode=cv2.BORDER_REPLICATE)


@pytest.mark.parametrize("direction", range(4))
@pytest.mark.parametrize("angle", [-18, -5, -0.42, 0, 0.15, 10, 36])
def test_single_tee_in_all_four_orientations(direction, angle):
    assert align.stripe_angle(marking(angle, direction)) == pytest.approx(angle, abs=0.05)


@pytest.mark.parametrize("direction", range(4))
def test_nearest_axis_without_quarter_turn(direction):
    runtime = Mock(stopped=False)
    angle = -5.0
    runtime.capture.side_effect = lambda: marking(angle, direction, height=600)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal angle
        assert dy == 0
        angle -= dx / 28
        return True

    with patch.object(align, "relative_camera", side_effect=rotate):
        assert align.align_white_line(runtime, lambda: False)
    assert abs(angle) <= 0.10


def test_long_tee_and_upward_branches():
    for frame in (road(0, 1), road(4, reverse=True)):
        assert align.stripe_angle(frame) is not None


def test_rejects_curb_cross_and_ambiguous_angle():
    for frame in (road(3, 0), road(35), marking(0, 0, "cross"), marking(45, 1, "bar"), marking(45, 0)):
        assert align.stripe_angle(frame) is None


@pytest.mark.parametrize("sensitivity", [3, 10, 35])
def test_camera_rechecks_without_walking(sensitivity):
    runtime = Mock(stopped=False)
    angle = -5.0
    runtime.capture.side_effect = lambda: road(angle)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal angle
        assert dy == 0
        angle -= dx / sensitivity
        return True

    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(align, "relative_camera", side_effect=rotate):
        assert run_movement_steps(runtime, parse_movement_steps({"movements": [["align_line", "0"]]}))
    assert abs(angle) <= 0.5
    assert runtime.capture.call_count >= 4
    runtime.hold_key.assert_not_called()


def test_uncertain_stalled_or_cancelled_alignment_stops_sequence():
    steps = (("align_line", 0.0), ("forward", 1.0))
    runtime = Mock(stopped=False)
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(align, "relative_camera", return_value=True) as move:
        runtime.capture.return_value = road(0, 0)
        assert not run_movement_steps(runtime, steps)
        move.assert_not_called()
        runtime.capture.return_value = road(-5)
        assert not run_movement_steps(runtime, steps)
        assert move.call_count == 2
        runtime.stopped = True
        assert not run_movement_steps(runtime, steps)
        assert move.call_count == 2
        runtime.hold_key.assert_not_called()
    with pytest.raises(ValueError):
        parse_movement_steps({"movements": [["align_line", "5"]]})


def soft_road(degrees: float):
    """Fractional edge coverage for subpixel slopes, with a non-integer center."""
    y, x = np.indices((540, 960))
    dy = y - 370.3 - (x - 480) * math.tan(math.radians(degrees))
    coverage = np.clip(6.5 - np.abs(dy), 0, 1)
    for pos in (280, 380, 570, 670):
        coverage[(np.abs(x - pos) < 9) & (dy > 0) & (dy < 95)] = 1
    return np.rint(np.array([95, 55, 32]) + coverage[..., None] * [130, 130, 112]).astype(np.uint8)


@pytest.mark.parametrize("angle", [-0.45, -0.12, -0.06, 0.0, 0.08, 0.11, 0.42])
def test_subpixel_slope(angle):
    assert align.stripe_angle(soft_road(angle)) == pytest.approx(angle, abs=0.01)


@pytest.mark.parametrize("angle", [-0.45, -0.12, 0.16, 0.35, 0.42])
def test_refines_previous_passes_without_false_stall(angle):
    runtime = Mock(stopped=False)
    runtime.capture.side_effect = lambda: soft_road(angle)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal angle
        assert 0 < abs(dx) <= 6 and dy == 0
        angle -= dx / 28
        return True

    with patch.object(align, "relative_camera", side_effect=rotate) as move:
        assert align.align_white_line(runtime, lambda: False)
        assert move.called
    assert abs(angle) <= 0.10


def test_three_consecutive_precise_readings_required():
    runtime = Mock(stopped=False)
    with patch.object(align, "stripe_angle", side_effect=[0.04, 0.05, 0.06, 0.04, 0.03, 0.02]), patch.object(
        align, "relative_camera", return_value=True
    ) as move:
        assert align.align_white_line(runtime, lambda: False)
        move.assert_called_once()
        assert runtime.capture.call_count == 6


def test_unreachable_precision_stops_instead_of_oscillating():
    runtime = Mock(stopped=False)
    with patch.object(align, "stripe_angle", side_effect=[0.16, -0.16, 0.16]), patch.object(
        align, "relative_camera", return_value=True
    ) as move:
        assert not align.align_white_line(runtime, lambda: False)
        assert move.call_count == 2

@pytest.mark.parametrize("direction", [0, 1])
@pytest.mark.parametrize("angle", [-36, -18, -5, -0.42, -0.15, -0.06, 0, 0.08, 0.11, 0.16, 2, 5, 13, 35])
def test_single_bar_both_axes(direction, angle):
    assert align.stripe_angle(marking(angle, direction, "bar")) == pytest.approx(angle, abs=0.02)


@pytest.mark.parametrize("direction", [0, 1])
@pytest.mark.parametrize("height", [540, 600])
def test_single_bar_alignment_converges_without_walking(direction, height):
    runtime = Mock(stopped=False)
    angle = -5.0
    runtime.capture.side_effect = lambda: marking(angle, direction, "bar", height)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal angle
        assert dy == 0
        angle -= dx / 28
        return True

    with patch.object(align, "relative_camera", side_effect=rotate):
        assert align.align_white_line(runtime, lambda: False)
    assert abs(angle) <= 0.10
    runtime.hold_key.assert_not_called()


def test_single_bar_requires_clear_endpoints_and_consistent_angles():
    other = np.roll(marking(8, 0, "bar"), 100, axis=0)
    assert align.stripe_angle(np.maximum(marking(-5, 0, "bar"), other)) is None
    frame = marking(0, 0, "bar")
    frame[:, 465:] = frame[0, 0]
    frame[:, :440] = frame[0, 0]
    assert align.stripe_angle(frame) is None
    assert align.stripe_angle(road(2, 0)) is None


def test_dim_tee_next_to_bright_hud_and_sheared_stem():
    frame = np.full((540, 960, 3), (103, 76, 58), np.uint8)
    frame[:36, 760:] = 255
    outline = np.array([[414, 378], [502, 348], [512, 358], [476, 370],
                        [502, 398], [488, 403], [463, 375], [424, 388]], np.int32)
    cv2.fillPoly(frame, [outline], (190, 147, 116), lineType=cv2.LINE_AA)
    assert align.stripe_angle(frame) == pytest.approx(-18.82, abs=0.3)


@pytest.mark.parametrize("center", [False, True])
def test_perspective_row_with_optional_center(center):
    left = np.roll(marking(-2.4, 0), (7, -230), axis=(0, 1))
    right = np.roll(marking(-1.2, 0), (-7, 230), axis=(0, 1))
    frame = np.maximum(left, right)
    if center:
        frame = np.maximum(frame, marking(-1.7, 0))
    assert align.stripe_angle(frame) == pytest.approx(-1.7 if center else -1.8, abs=0.05)


@pytest.mark.parametrize("other", [4, -4])
def test_mixed_horizontal_and_vertical_markings(other):
    tee = np.roll(marking(4, 0), -160, axis=1)
    bar = np.roll(marking(other, 1, "bar"), 160, axis=1)
    messages = []
    result = align.stripe_angle(np.maximum(tee, bar), messages.append)
    assert "横T形" in messages[0] and "竖直线" in messages[0]
    if other == 4:
        assert result == pytest.approx(4, abs=0.05)
    else:
        assert result is None and "冲突" in messages[0]


def test_cached_conflict_keeps_diagnostics_and_does_not_reuse_a_mutated_buffer():
    frame = np.maximum(road(2), np.roll(marking(-6, 0), -150, axis=0))
    messages = []
    align._STRIPE_READINGS.clear()
    with patch.object(align, "_read_stripe", wraps=align._read_stripe) as measure:
        assert align.stripe_angle(frame) is None
        assert align.stripe_angle(frame.copy(), messages.append) is None
        assert "冲突" in messages[-1]
        frame[:] = road(2)
        assert align.stripe_angle(frame, messages.append) == pytest.approx(2, abs=0.1)
        assert "冲突" not in messages[-1]
        assert measure.call_count == 2


def test_ladder_does_not_hide_conflicting_tee():
    tee = np.roll(marking(-6, 0), -150, axis=0)
    assert align.stripe_angle(np.maximum(road(2), tee)) is None
    tee = np.roll(marking(2, 0), -150, axis=0)
    assert align.stripe_angle(np.maximum(road(2), tee)) == pytest.approx(2, abs=0.1)


@pytest.mark.parametrize(("level", "angle"), [("fast", 0.09), ("0", 0.049), ("fine", 0.029)])
def test_precision_cutoffs(level, angle):
    runtime = Mock(stopped=False)
    route = parse_movement_steps({"movements": [["align_line", level]]})
    readings = [angle + 0.02, angle, angle, angle]
    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(align, "stripe_angle", side_effect=readings), patch.object(
        align, "relative_camera", return_value=True
    ) as move:
        assert run_movement_steps(runtime, route)
        move.assert_called_once()
        assert runtime.capture.call_count == 4
