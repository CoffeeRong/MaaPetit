import json

import numpy as np
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from maapetit.agent.action import custom_movement
from maapetit.agent.action.custom_movement import CustomMovementAction
from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps


class MovementStepsTests(TestCase):
    def test_chair_steps_tap_then_wait_for_animation(self):
        runtime = Mock(stopped=False)
        route = [["chair_sit", "2"], ["chair_left", 2], ["chair_right", "2"], ["chair_stand", 2.0]]
        steps = parse_movement_steps({"movements": json.dumps(route)})
        self.assertTrue(run_movement_steps(runtime, steps))
        self.assertEqual(runtime.press_key.call_args_list, [
            call(key, post_delay=2.0) for key in ("interact", "left", "right", "interact")
        ])
        runtime.hold_key.assert_not_called()
        runtime.press_key.reset_mock()
        runtime.press_key.return_value = False
        self.assertFalse(run_movement_steps(runtime, steps))
        runtime.press_key.assert_called_once_with("interact", post_delay=2.0)
        with self.assertRaises(ValueError):
            parse_movement_steps({"movements": [["chair_left", 1]]})

    def test_turns_and_tool_presets(self):
        runtime = Mock(stopped=False)
        steps = parse_movement_steps({"movements": [
            ["turn_left", 90], ["turn_right", 45], ["pickup_tap", 0.08],
            ["pickup_hold", 0.65], ["left_tap", 0.08], ["left_hold", 2.5],
        ]})
        runtime.capture.return_value = np.zeros((720, 1280, 3), np.uint8)
        with patch("maapetit.agent.action.movement_steps._load_saved_yaw_px_per_deg", return_value=10), \
                patch("maapetit.agent.action.exit_turn.relative_camera") as move:
            self.assertTrue(run_movement_steps(runtime, steps))
            self.assertEqual([c.args[1] for c in move.call_args_list], [-120] * 7 + [-60] + [120] * 3 + [90])
            runtime.reset_mock()
            move.return_value = False
            self.assertFalse(run_movement_steps(runtime, steps))
            runtime.hold_key.assert_not_called()

    def test_tool_bindings(self):
        runtime = Mock(stopped=False)
        self.assertTrue(run_movement_steps(runtime, (
            ("pickup_tap", 0.08), ("pickup_hold", 0.65), ("left_tap", 0.08), ("left_hold", 2.5),
        )))
        self.assertEqual(runtime.hold_key.call_args_list, [
            call("interact", 0.08), call("interact", 0.65), call("primary_action", 0.08), call("primary_action", 2.5),
        ])

    def test_parses_json_or_list_steps_in_order_and_skips_disabled(self):
        steps = [["forward", "1.25"], ["off", "bad"], ["wait", "0.01"],
                 ["left", 30], ["right", 2.5], ["backward", 0.8]]
        expected = (("forward", 1.25), ("wait", 0.01), ("left", 30.0),
                    ("right", 2.5), ("backward", 0.8))
        self.assertEqual(parse_movement_steps({"movements": json.dumps(steps)}), expected)
        self.assertEqual(parse_movement_steps({"movements": steps}), expected)

    def test_returns_default_steps_only_when_movements_key_is_absent(self):
        default = (("forward", 1.0),)
        self.assertEqual(parse_movement_steps({}, default_steps=default), default)
        self.assertEqual(parse_movement_steps({"movements": "[]"}, default_steps=default), ())

    def test_grid_and_manual_milliseconds(self):
        fixture = Path(__file__).parent / "fixtures" / "movement_cells.json"
        for cells, duration in json.loads(fixture.read_text(encoding="utf8")).items():
            for direction in ("forward", "backward", "left", "right"):
                steps = parse_movement_steps({"movements": [[direction, "cells:" + cells]]})
                self.assertEqual(steps, ((direction, float(duration)),))
        steps = parse_movement_steps({"movements": [["wait", "0.123"], ["turn_left", "10.125"]]})
        self.assertEqual(steps, (("wait", 0.123), ("turn_left", 10.125)))

    def test_rejects_invalid_steps_and_durations(self):
        invalid = [
            {"movements": [["wait", "cells:1"]]},
            {"movements": [["forward", "cells:150"]]},
            {"movements": [["forward", "cells:0"]]},
            {"movements": [["left", "0.1234"]]},
            {"movements": [["turn_left", 0]]},
            {"movements": [["turn_right", 360.01]]},
            {"movements": "{"},
            {"movements": None},
            {"movements": {}},
            {"movements": [{}]},
            {"movements": [["Esc", "1"]]},
            {"movements": [["forward"]]},
            {"movements": [["forward", "0.001"]]},
            {"movements": [["forward", "30.01"]]},
            {"movements": [["forward", "nan"]]},
            {"movements": [["forward", True]]},
            {"movements": [["wait", -1]]},
        ]
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(ValueError):
                parse_movement_steps(params)


class CustomMovementActionTests(TestCase):
    def make_runtime(self):
        return SimpleNamespace(
            stopped=False,
            hold_key=Mock(return_value=True),
            sleep=Mock(),
            log=Mock(),
        )

    def test_replays_steps_in_order_and_logs_completion(self):
        runtime = self.make_runtime()
        events = Mock()
        events.attach_mock(runtime.hold_key, "hold_key")
        events.attach_mock(runtime.sleep, "sleep")
        steps = [["forward", "1.25"], ["off", "bad"], ["wait", "0.01"], ["left", 30]]
        argv = SimpleNamespace(custom_action_param=json.dumps({"movements": json.dumps(steps)}))
        with patch.object(custom_movement, "Runtime", return_value=runtime):
            action = CustomMovementAction()
            self.assertTrue(action.run.__wrapped__(action, None, argv))
        self.assertEqual(events.mock_calls, [
            call.hold_key("forward", 1.25), call.sleep(0.01), call.hold_key("left", 30.0),
        ])
        runtime.log.assert_called_once_with("自定义行动：已完成配置的行动。")

    def test_empty_steps_is_a_no_op_success(self):
        runtime = self.make_runtime()
        argv = SimpleNamespace(custom_action_param={})
        with patch.object(custom_movement, "Runtime", return_value=runtime):
            action = CustomMovementAction()
            self.assertTrue(action.run.__wrapped__(action, None, argv))
        runtime.hold_key.assert_not_called()
        runtime.sleep.assert_not_called()
        runtime.log.assert_called_once_with("自定义行动：未配置行动步骤，未执行任何操作。")

    def test_stops_immediately_on_failed_movement(self):
        runtime = self.make_runtime()
        runtime.hold_key.side_effect = [True, False]
        steps = [["forward", "1"], ["left", "2"], ["backward", "3"]]
        argv = SimpleNamespace(custom_action_param=json.dumps({"movements": json.dumps(steps)}))
        with patch.object(custom_movement, "Runtime", return_value=runtime):
            action = CustomMovementAction()
            self.assertFalse(action.run.__wrapped__(action, None, argv))
        self.assertEqual(runtime.hold_key.call_args_list, [call("forward", 1.0), call("left", 2.0)])
        self.assertEqual(runtime.log.call_args.args[0], "自定义行动：行动失败，停止任务。")

    def test_stop_during_wait_skips_remaining_steps(self):
        runtime = self.make_runtime()
        runtime.sleep.side_effect = lambda _: setattr(runtime, "stopped", True)
        steps = [["wait", "0.2"], ["left", "1"]]
        argv = SimpleNamespace(custom_action_param={"movements": json.dumps(steps)})
        with patch.object(custom_movement, "Runtime", return_value=runtime):
            action = CustomMovementAction()
            self.assertFalse(action.run.__wrapped__(action, None, argv))
        runtime.hold_key.assert_not_called()
        runtime.log.assert_not_called()

    def test_invalid_params_rejected_before_any_input(self):
        runtime = self.make_runtime()
        with patch.object(custom_movement, "Runtime", return_value=runtime):
            action = CustomMovementAction()
            for params in ({"movements": "invalid"}, {"movements": [["forward", "0"]]},
                           {"movements": [["Esc", "1"]]}, "{"):
                with self.subTest(params=params):
                    argv = SimpleNamespace(custom_action_param=params)
                    self.assertFalse(action.run.__wrapped__(action, None, argv))
        runtime.hold_key.assert_not_called()
        runtime.sleep.assert_not_called()
        self.assertEqual(runtime.log.call_count, 4)

    def test_run_movement_steps_respects_deadline(self):
        runtime = self.make_runtime()
        runtime.hold_key.side_effect = lambda *_args: False
        steps = parse_movement_steps({"movements": [["forward", "1"]]})
        self.assertFalse(run_movement_steps(runtime, steps))
        self.assertTrue(run_movement_steps(runtime, ()))


def test_saved_precision_contract():
    from maapetit.agent.action import movement_steps as steps

    levels = json.loads((Path(__file__).parent / "fixtures/movement_precision.json").read_text("utf8"))
    for level, expected in levels.items():
        for i, (action, function) in enumerate([
            ("align_line", "align_white_line"), ("align_grid", "align_tile_grid"), ("align_player", "align_player"),
        ]):
            runtime = Mock(stopped=False)
            with (
                patch.object(steps, "relative_camera", return_value=True) as pitch,
                patch.object(steps, function, return_value=True) as align,
            ):
                runtime.attach_mock(pitch, "pitch")
                runtime.attach_mock(align, "align")
                route = parse_movement_steps({"movements": [[action, level]]})
                assert run_movement_steps(runtime, route)
                assert pitch.call_args_list == [call(runtime.controller, 0, 250, humanize=False)] * 10
                assert runtime.mock_calls[-2] == call.sleep(0.2)
                assert runtime.mock_calls[-1][0] == "align"
                assert align.call_args.kwargs == {"step" if i == 2 else "tolerance": expected[i]}


def test_failed_or_interrupted_pitch_blocks_alignment_and_walking():
    from maapetit.agent.action import movement_steps as steps

    for reason in ("failed", "stopped", "expired"):
        runtime = Mock(stopped=False)

        def move(*args, **kwargs):
            runtime.stopped = reason == "stopped"
            return reason != "failed"

        with (
            patch.object(steps, "relative_camera", side_effect=move) as pitch,
            patch.object(steps, "align_white_line") as align,
        ):
            assert not run_movement_steps(
                runtime, (("align_line", 0), ("forward", 1)),
                expired=lambda: reason == "expired" and pitch.called,
            )
            pitch.assert_called_once()
            align.assert_not_called()
            runtime.hold_key.assert_not_called()
