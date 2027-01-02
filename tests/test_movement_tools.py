import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

import cv2
import numpy as np
import pytest

from maapetit.agent.action import forward_fishing, movement_steps, movement_tools
from maapetit.agent.action.pond_route import Lost, PondAborted
from maapetit.agent.game_view import GameViewport
from maapetit.agent.task_control import TaskStopped

FIXTURE = json.loads((Path(__file__).parent / "fixtures/movement_tools.json").read_text())
FRAME = np.zeros((720, 1280, 3), np.uint8)


def test_step_contract_and_stop_before_next_action():
    assert tuple(FIXTURE["tools"]) == movement_tools.TOOLS
    for tool in FIXTURE["tools"]:
        assert movement_steps.parse_movement_steps({"movements": [["switch_tool", tool]]}) == (
            ("switch_tool", tool),
        )
    for invalid in FIXTURE["invalid"]:
        with pytest.raises(ValueError):
            movement_steps.parse_movement_steps({"movements": [invalid]})
    steps = movement_steps.parse_movement_steps({"movements": FIXTURE["route"]})
    runtime = Mock(stopped=False)
    with (
        patch.object(movement_steps, "switch_tool", return_value=True) as switch,
        patch.object(forward_fishing, "fish_forward", return_value=False) as fish,
    ):
        assert not movement_steps.run_movement_steps(runtime, steps, task_id=123)
        assert fish.call_args.args[2] == 123
        assert switch.call_count == 1
        runtime.sleep.assert_not_called()
        fish.return_value = True
        assert movement_steps.run_movement_steps(runtime, steps)
        assert switch.call_args.args[1] == "hand"
        runtime.sleep.assert_called_with(0.125)


@pytest.mark.parametrize("width,height", [(1366, 768), (1920, 1200), (2560, 1600), (3440, 1440)])
def test_tool_centers_map_to_game_pixels(width, height):
    viewport = GameViewport((width, height), 0, height)
    scale = min(width / 1280, height / 720)
    frame = np.full((height, width, 3), 78, np.uint8)
    expected = {}
    # Swap positions relative to the default wheel. Render from an independent
    # game-pixel center, then normalize through the same viewport as Runtime.
    for name, dx, dy in (("rod", 165, -28), ("shovel", 0, -168), ("hand", -145, 86)):
        x, y = round(width / 2 + dx * scale), round(height / 2 + dy * scale)
        expected[name] = (x, y)
        cv2.circle(frame, (x, y), round(40 * scale), (202, 225, 235), -1, cv2.LINE_AA)
        r = round(28 * scale)
        ink = cv2.resize(movement_tools._TEMPLATES[name], (2 * r, 2 * r), interpolation=cv2.INTER_NEAREST)
        frame[y-r:y+r, x-r:x+r] = (210 - 85 * ink[:, :, None]).astype(np.uint8)
    found = movement_tools.wheel_slots(viewport.normalize(frame), viewport.horizontal_scale, viewport.vertical_scale)
    assert set(found) == set(expected)
    for name, point in expected.items():
        assert viewport.to_capture(*found[name]) == pytest.approx(point, abs=6 * scale)


def test_wheel_wait_move_and_click():
    assert not movement_tools.wheel_slots(FRAME, 1, 1)
    runtime = Mock(stopped=False)
    with patch.object(movement_tools, "wheel_slots", side_effect=[{}, {"rod": (640, 191)}, {}]):
        assert movement_tools.switch_tool(runtime, "rod", lambda: False)
    assert runtime.method_calls == [
        call.press_key("tool_ring", post_delay=0.32), call.capture(), call.sleep(0.15),
        call.capture(), call.move(640, 191), call.sleep(0.12),
        call.click(640, 191, post_delay=0.5), call.capture(),
    ]


def test_unknown_wheel_and_cancel_never_click():
    runtime = Mock(stopped=False)
    with patch.object(movement_tools, "wheel_slots", return_value={"net": (10, 15)}):
        assert not movement_tools.switch_tool(runtime, "rod", lambda: False)
        runtime.move.assert_not_called()
        runtime.sleep.side_effect = lambda _: setattr(runtime, "stopped", True)
        assert not movement_tools.switch_tool(runtime, "net", lambda: False)
    runtime.click.assert_not_called()


def session_with(observations):
    session = object.__new__(forward_fishing.ForwardFishing)
    session.rt = Mock(stopped=False)
    session.route = Mock()
    session.route.expired.return_value = False
    session.adapter = Mock()
    session.stop = Mock()
    session.start_session = Mock()
    session.check_hud = Mock(return_value=FRAME)
    session.count = Mock()
    session.fv = Mock()
    session.cast = Mock(return_value=SimpleNamespace(status="caught"))
    observations = iter(observations)

    def confirm(pond, frame):
        observation = next(observations)
        session.observed_water = None if observation is None else np.ones((720, 1280), np.uint8)
        return (object(), frame) if observation else None

    session.confirm = Mock(side_effect=confirm)
    return session


def test_equipped_rod_skips_second_capture_and_active_cast_skips_tab():
    session = session_with([])
    session.route.capture.return_value = FRAME
    with (
        patch.object(forward_fishing.PondFishing, "equip") as verify,
        patch.object(forward_fishing, "switch_tool", return_value=True) as switch,
    ):
        session.fv.is_fishing_rod_equipped.return_value = True
        session.equip()
        session.route.capture.assert_called_once_with()
        verify.assert_not_called()
        switch.assert_not_called()

        session.fv.is_fishing_rod_equipped.return_value = False
        session.fv.is_fishing_rod_active.return_value = True
        session.equip()
        switch.assert_not_called()
        verify.assert_called_once_with()

        session.fv.is_fishing_rod_active.return_value = False
        session.equip()
        switch.assert_called_once_with(session.rt, "rod", session.route.expired)
        assert verify.call_count == 2
        switch.return_value = False
        session.equip()
        assert verify.call_count == 3
        session.route.expired.return_value = True
        with pytest.raises(PondAborted):
            session.equip()
        assert verify.call_count == 3


def test_unknown_action_never_reaches_keyboard():
    runtime = Mock(stopped=False)
    assert not movement_steps.run_movement_steps(runtime, (("Esc", 1.0), ("forward", 1.0)))
    runtime.hold_key.assert_not_called()


@pytest.mark.parametrize("reason", ["failed", "expired", "stopped"])
def test_fishing_stops_when_pitch_cannot_finish(reason):
    session = session_with([True])

    def move(controller, dx, dy):
        session.rt.stopped = reason == "stopped"
        session.route.expired.return_value = reason == "expired"
        return reason != "failed"

    with patch("maapetit.agent.navigation.controller.relative_camera", side_effect=move) as camera:
        with pytest.raises(TaskStopped if reason == "stopped" else PondAborted):
            session.run_session()
    camera.assert_called_once_with(session.rt.controller, 0, 250)
    session.check_hud.assert_not_called()
    session.cast.assert_not_called()


def test_wrong_side_water_skips_detection_and_keeps_full_mask_when_visible():
    session = session_with([])
    del session.confirm
    session.cached = None
    session.remaining = 0
    session.look = False
    session.observed_water = np.ones((720, 1280), np.uint8)
    water = np.zeros_like(session.observed_water)
    water[500:, :] = 1  # Behind the player.
    water[20:135, 190:270] = 1  # Sky / distant water in the door replay.
    water[200:250, 600:650] = 1
    water[200, 600] = 0  # 2499 in the forward sector.
    session.segment = Mock(return_value=SimpleNamespace(water_mask=water, water_px=np.count_nonzero(water)))
    session.detect = Mock(return_value=[])
    session.cast_candidates = Mock(return_value=[])
    assert session._scan() == (False, None)
    session.detect.assert_not_called()
    assert session.observed_water is None

    water[200, 600] = 1
    assert session._scan() == (True, None)
    session.detect.assert_called_once_with(FRAME, water)
    assert session.cast_candidates.call_args.args[1] is water
    assert session.segment.call_count == 2


def test_stationary_fishing_resets_empty_streak_and_limits_area():
    session = session_with([False, False, True, False, True, False, False, False])
    fishes = [SimpleNamespace(cx=x, cy=y) for x, y in [(650, 251), (77, 290), (660, 565), (650, 134)]]
    assert session.in_pond(fishes) == fishes[:1]
    with patch.object(forward_fishing, "pitch_to_top_down"):
        assert session.run_session()
    assert session.cast.call_count == 2
    assert session.confirm.call_count == 8
    session.route.stand.assert_not_called()
    session.rt.hold_key.assert_not_called()


def test_missing_water_failed_cast_and_stop_are_not_empty_scans():
    with patch.object(forward_fishing, "pitch_to_top_down"):
        with pytest.raises(Lost):
            session_with([False, False, None, None, None]).run_session()
        session = session_with([True] * 3)
        session.cast.return_value.status = "failed"
        with pytest.raises(PondAborted):
            session.run_session()
        session = session_with([True])
        session.cast.return_value.status = "stopped"
        with pytest.raises(TaskStopped):
            session.run_session()


@pytest.mark.parametrize("stop", [True, False])
def test_hold_mode_releases_tab_without_clicking(stop):
    runtime = MagicMock(stopped=False)
    slots = {"rod": (640, 191)}
    if stop:
        runtime.move.side_effect = TaskStopped("停止")
    with patch.object(movement_tools, "wheel_slots", side_effect=[{}] * 5 + [slots, {}]):
        if stop:
            with pytest.raises(TaskStopped):
                movement_tools.switch_tool(runtime, "rod", lambda: False)
        else:
            assert movement_tools.switch_tool(runtime, "rod", lambda: False)
            runtime.sleep.assert_called_with(0.5)
    runtime.pressed_keys.assert_called_once_with(["tool_ring"])
    runtime.pressed_keys.return_value.__exit__.assert_called_once()
    runtime.move.assert_called_once_with(640, 191)
    runtime.click.assert_not_called()


def test_stuck_wheel_closes_and_fails():
    runtime = Mock(stopped=False)
    with patch.object(movement_tools, "wheel_slots", return_value={"rod": (640, 191)}):
        assert not movement_tools.switch_tool(runtime, "rod", lambda: False)
    runtime.click.assert_called_once()
    assert runtime.press_key.call_args_list == [
        call("tool_ring", post_delay=0.32), call("tool_ring", post_delay=0.2),
    ]


def test_unreachable_fish_is_temporarily_skipped():
    session = session_with([True, False, False, False])
    session.skip = []
    session.cast.return_value.status = "retry_route"
    session.confirm.side_effect = [(SimpleNamespace(cx=540, cy=260), FRAME), None, None, None]
    session.observed_water = np.ones((720, 1280), np.uint8)
    with patch.object(forward_fishing, "pitch_to_top_down"):
        assert session.run_session()
    assert len(session.skip) == 1 and session.skip[0][:2] == (540, 260)
    session.cast.assert_called_once()
