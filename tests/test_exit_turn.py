"""Direct camera turns and ground alignment."""
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest

from maapetit.agent.action import exit_turn
from maapetit.agent.action.movement_steps import run_movement_steps


@pytest.fixture(autouse=True)
def isolated_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("MAAPETIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PI_MAAPETIT_DEV_MODE", "1")


def test_production_does_not_save_or_log_turn_views(tmp_path, monkeypatch):
    monkeypatch.delenv("PI_MAAPETIT_DEV_MODE")
    runtime = Mock()
    with patch.object(exit_turn.diagnostics, "save_image") as save:
        for name in ("origin", "landing", "final"):
            exit_turn._save_view(runtime, name, np.zeros((720, 1280, 3), np.uint8))
    save.assert_not_called()
    runtime.log.assert_not_called()
    assert not (tmp_path / "debug").exists()


@pytest.mark.parametrize("height", [720, 800])
def test_reference_masks_both_uids_and_preserves_input(tmp_path, height):
    frame = np.full((height, 1280, 3), 255, np.uint8)
    exit_turn._save_view(Mock(), "origin", frame)
    path = tmp_path / "debug/vision/exit_turn_origin.png"
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert image.shape == frame.shape and frame.min() == 255
    for x, y, w, h in exit_turn.diagnostics.uid_boxes(1280, height):
        assert not image[y:y+h, x:x+w].any()
    assert not image[-20:, -140:].any()
    assert image[360, 640].min() == 255


def test_turn_stops_when_background_is_unavailable():
    runtime = Mock(stopped=False)
    runtime.capture.return_value = np.zeros((720, 1280, 3), np.uint8)
    with patch("maapetit.agent.action.movement_steps.travel_to_room", return_value=True), \
            patch("maapetit.agent.action.movement_steps.back_out_of_room", return_value=True), \
            patch.object(exit_turn, "relative_camera") as move:
        assert not run_movement_steps(runtime, (("neighbor_anchor", "any"), ("forward", 1)))
    move.assert_not_called()
    runtime.hold_key.assert_not_called()


@pytest.mark.parametrize("failure", ["stop", "rejected", "frozen"])
def test_turn_requires_camera_response(failure):
    runtime = Mock(stopped=False)
    runtime.capture.return_value = np.random.default_rng(6).integers(0, 256, (360, 640, 3), dtype=np.uint8)
    with patch.object(exit_turn, "relative_camera", return_value=failure != "rejected") as move:
        assert not exit_turn.turn_from_exit(runtime, lambda: failure == "stop" and move.called, 16)
    if failure != "frozen":
        move.assert_called_once()


def test_exit_waits_four_seconds_before_reference(tmp_path):
    runtime = Mock(stopped=False)
    frame = np.random.default_rng(5).integers(0, 256, (360, 640, 3), dtype=np.uint8)
    frame[120:210, 270:300] = (0, 145, 240)
    events = []
    runtime.sleep.side_effect = events.append
    runtime.capture.side_effect = lambda: events.append("capture") or frame
    with patch.object(exit_turn, "relative_camera", return_value=False) as move:
        assert not exit_turn.turn_from_exit(runtime, lambda: False, 16)
    assert events == [4.0, "capture"]
    move.assert_called_once()
    assert (tmp_path / "debug/vision/exit_turn_origin.png").exists()


def test_stop_during_exit_wait():
    runtime = Mock(stopped=False)
    runtime.sleep.side_effect = lambda seconds: setattr(runtime, "stopped", True)
    with patch.object(exit_turn, "relative_camera") as move:
        assert not exit_turn.turn_from_exit(runtime, lambda: False, 16)
    runtime.sleep.assert_called_once_with(4.0)
    runtime.capture.assert_not_called()
    move.assert_not_called()


@pytest.mark.parametrize("angle", [-180, -90, 90, 180])
def test_default_turn_preserves_initial_offset(angle):
    runtime = Mock(stopped=False)
    position = 0
    scale = 19.5

    def capture():
        return np.full((360, 640, 3), 40 if not position else 100, np.uint8)

    def rotate(controller, dx, dy, *, humanize):
        nonlocal position
        assert 0 < abs(dx) <= 120 and dy == 0 and not humanize
        position += dx
        return True

    def read(frame, report):
        return 4 + (angle - position / scale) * 0.6 if position else 4

    runtime.capture.side_effect = capture
    direction = "turn_left" if angle < 0 else "turn_right"
    with patch("maapetit.agent.action.movement_steps._load_saved_yaw_px_per_deg", return_value=None), \
            patch.object(exit_turn, "relative_camera", side_effect=rotate) as move, \
            patch.object(exit_turn, "stripe_angle", side_effect=read):
        assert run_movement_steps(runtime, ((direction, abs(angle)),))
    assert abs(position / scale - angle) < 0.2
    assert sum(abs(c.args[1]) for c in move.call_args_list) < abs(angle) * 21


@pytest.mark.parametrize("kind", ["白线", "地砖"])
def test_direct_exit_uses_visible_axis_without_orbit(kind, tmp_path):
    runtime = Mock(stopped=False)
    position = 0
    runtime.capture.side_effect = lambda: np.tile(np.arange(128, dtype=np.uint8)[:, None, None],
                                                  (1, 240, 3)) + (75 if position else 0)

    def move(controller, dx, dy, *, humanize):
        nonlocal position
        position += dx
        assert 0 < position < 3600
        return True

    def skew(*args):
        return (3420 - position) / 30

    with patch.object(exit_turn, "relative_camera", side_effect=move), \
            patch.object(exit_turn, "stripe_angle", side_effect=skew if kind == "白线" else lambda *a: None), \
            patch.object(exit_turn, "paving_angle", side_effect=skew):
        assert exit_turn.turn_from_exit(runtime, lambda: False, 1680 / 90)
    assert abs(skew()) <= (0.1 if kind == "白线" else 1)
    assert {p.stem.removeprefix("exit_turn_") for p in (tmp_path / "debug/vision").glob("*.png")} == {"origin", "landing", "final"}


def test_missing_ground_reference_does_not_continue_exit():
    runtime = Mock(stopped=False)
    start = np.random.default_rng(9).integers(0, 256, (360, 640, 3), dtype=np.uint8)
    runtime.capture.side_effect = [start] + [np.zeros_like(start)] * 3
    with patch.object(exit_turn, "relative_camera", return_value=True) as move:
        assert not exit_turn.turn_from_exit(runtime, lambda: False, 1680 / 90)
    assert sum(c.args[1] for c in move.call_args_list) == 3360
