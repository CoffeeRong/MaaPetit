from unittest.mock import Mock, patch

import numpy as np
import pytest

from maapetit.agent.action import player_alignment as player
from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps


def test_player_step():
    assert parse_movement_steps({"movements": [["align_player", "0"]]}) == (("align_player", 0.0),)
    with pytest.raises(ValueError):
        parse_movement_steps({"movements": [["align_player", "1"]]})


@pytest.mark.parametrize("width", [1152, 1280])
def test_reflected_edges(width):
    frame = np.zeros((720, width, 3), np.uint8)
    assert player.back_score(frame) == 0
    frame[300:426, width//2-16:width//2+16] = 200
    assert player.back_score(frame) > 0.6
    frame[:, width//2:] = 0
    assert player.back_score(frame) < 0.3


@pytest.mark.parametrize("goal", [-16, -8, 0, 4, 18, 30, None])
def test_feedback_and_failed_recovery(goal):
    runtime = Mock(stopped=False)
    pos = 0

    def camera(controller, dx, dy, *, humanize):
        nonlocal pos
        assert dy == 0 and not humanize
        pos += dx
        return True

    def score(frame):
        return 0.6 if goal is None else max(0.1, 0.7 - 0.035 * abs(goal - pos / 8))

    with patch("maapetit.agent.action.movement_steps.relative_camera", return_value=True), \
            patch.object(player, "_load_saved_yaw_px_per_deg", return_value=8), \
            patch.object(player, "relative_camera", side_effect=camera), \
            patch.object(player, "back_score", side_effect=score):
        success = run_movement_steps(runtime, (("align_player", 0), ("wait", 1)))
    expected = goal is not None and abs(goal) <= 18
    assert success == expected
    assert pos == (goal * 8 if expected else 0)
    runtime.hold_key.assert_not_called()
    runtime.press_key.assert_not_called()


def test_cancel_during_rotation():
    runtime = Mock(stopped=False)
    with patch.object(player, "back_score", return_value=0.4), \
            patch.object(player, "relative_camera", return_value=True) as rotate:
        assert not player.align_player(runtime, lambda: rotate.called)
    rotate.assert_called_once()
