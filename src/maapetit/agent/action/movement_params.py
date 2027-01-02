"""Decode saved custom actions before any keyboard or mouse input."""
from __future__ import annotations

from collections.abc import Mapping
import json
import re

from maapetit.agent.action.movement_tools import TOOLS
from maapetit.agent.navigation.motion_kinematics import DeadReckoningKinematics

MovementStep = tuple[str, float | str]
TURNS = ("turn_left", "turn_right")
CHAIR_KEYS = {
    "chair_sit": "interact", "chair_stand": "interact",
    "chair_left": "left", "chair_right": "right",
}
CHAIR_ANIMATION_SECONDS = 2.0
WALKING = ("forward", "backward", "left", "right")
HOLD_KEYS = {
    **{key: key for key in WALKING},
    "pickup_tap": "interact", "pickup_hold": "interact",
    "left_tap": "primary_action", "left_hold": "primary_action",
}
ALIGNMENTS = ("align_line", "align_grid", "align_player")
# Stored "0" remains the default for existing steps, not a duration in seconds.
ALIGNMENT_LEVELS = {
    "fast": (0.10, 4.0, 4),
    "0": (0.05, 2.5, 2),
    "fine": (0.03, 1.0, 1),
}
DOORS = ("enter_building", "exit_building")
ROOM_ACTIONS = ("neighbor_room", "neighbor_anchor")


def _step_value(direction: str, value: str | int | float, index: int) -> float | str:
    if direction == "switch_tool":
        if not isinstance(value, str) or value not in TOOLS:
            raise ValueError(f"第 {index} 步工具无效。")
        return value
    if direction in ROOM_ACTIONS:
        if not isinstance(value, str) or not re.fullmatch(r"any|[一-鿿]{1,12}", value):
            raise ValueError(f"第 {index} 步友邻名字无效。")
        return value

    raw = str(value).strip()
    if direction in ALIGNMENTS:
        if raw in ("0", "0.0"):
            return 0.0
        if raw not in ALIGNMENT_LEVELS:
            raise ValueError(f"第 {index} 步校准精度无效。")
        return raw
    if direction in DOORS or direction == "fish_forward":
        if raw not in ("0", "0.0"):
            action = "前方区域钓鱼" if direction == "fish_forward" else "进出建筑"
            raise ValueError(f"第 {index} 步{action}无需填写时长。")
        return 0.0
    if direction in CHAIR_KEYS:
        if not re.fullmatch(r"2(?:[.]0{1,3})?", raw):
            raise ValueError(f"第 {index} 步椅子动作的动画时长固定为 2 秒。")
        return CHAIR_ANIMATION_SECONDS
    if direction in TURNS:
        if not re.fullmatch(r"[1-9][0-9]{0,2}(?:[.][0-9]{1,3})?", raw) or float(raw) > 360:
            raise ValueError(f"第 {index} 步转角应为 1 到 360 度，最多三位小数。")
        return float(raw)
    if direction != "wait" and direction not in HOLD_KEYS:
        raise ValueError(f"第 {index} 步方向无效。")
    if direction in WALKING and re.fullmatch(r"cells:[1-9][0-9]{0,2}", raw):
        # Each step releases the key, so start the next one from rest.
        meters = int(raw[6:]) * 0.6
        raw = f"{DeadReckoningKinematics.compute_cn_chord_hold_s(meters):.3f}"
    if not re.fullmatch(r"(?:0|[1-9][0-9]?)(?:[.][0-9]{1,3})?", raw) or not 0.01 <= float(raw) <= 30:
        raise ValueError(f"第 {index} 步时长应为 0.01 到 30 秒，最多三位小数。")
    return float(raw)


def parse_movement_steps(
    params: Mapping[str, object],
    *,
    default_steps: tuple[MovementStep, ...] = (),
) -> tuple[MovementStep, ...]:
    """Parse and validate an ordered list of movement/wait steps from action params.

    ``params["movements"]`` accepts either a JSON-encoded list string or a list value.
    When the key is absent, ``default_steps`` is returned unchanged.
    """
    if "movements" not in params:
        return default_steps
    route = params["movements"]
    if isinstance(route, str):
        try:
            route = json.loads(route)
        except json.JSONDecodeError as error:
            raise ValueError("移动步骤必须是 JSON 列表。") from error
    if not isinstance(route, list):
        raise ValueError("移动步骤必须是列表。")
    steps: list[MovementStep] = []
    for index, step in enumerate(route, 1):
        if not isinstance(step, list) or len(step) != 2:
            raise ValueError(f"第 {index} 步格式无效。")
        direction, value = step
        if not isinstance(direction, str) or not isinstance(value, (str, int, float)):
            raise ValueError(f"第 {index} 步格式无效。")
        if direction == "off":
            continue
        steps.append((direction, _step_value(direction, value, index)))
    return tuple(steps)
