"""Run validated custom actions in sequence."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial

from maapetit.agent.action.building_movement import back_out_of_room, travel_to_room, use_door
from maapetit.agent.action.exit_turn import turn_camera, turn_from_exit
from maapetit.agent.action.grid_alignment import align_tile_grid
from maapetit.agent.action.inland.calibration import _load_saved_yaw_px_per_deg
from maapetit.agent.action.movement_params import (
    ALIGNMENT_LEVELS, ALIGNMENTS, CHAIR_ANIMATION_SECONDS, CHAIR_KEYS, DOORS, HOLD_KEYS,
    ROOM_ACTIONS, TURNS, MovementStep as MovementStep, parse_movement_steps as parse_movement_steps,
)
from maapetit.agent.action.movement_tools import switch_tool
from maapetit.agent.action.player_alignment import align_player
from maapetit.agent.action.white_line_alignment import align_white_line
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.navigation.controller import relative_camera
from maapetit.agent.navigation.motion import pitch_to_top_down

# Fallback quarter turn when no saved camera calibration is available.
_TURN_PX_PER_DEG = 1680 / 90


def _no_deadline() -> bool:
    return False


def _raise_camera(runtime: Runtime, expired: Callable[[], bool]) -> bool:
    # Keep each move within relative_camera's 300-pixel vertical limit.
    steps, dy = 10, 250
    runtime.log(f"校准前向下滑动鼠标 {steps * dy} 像素，抬高镜头至俯视角度。")
    ok = pitch_to_top_down(
        runtime, runtime._foreground_input(), steps=steps, dy_step=dy, step_delay=0.06, settle_delay=0.2,
        relative_camera_fn=partial(relative_camera, humanize=False), expired=expired,
    )
    if not ok and not (runtime.stopped or expired()):
        runtime.log("抬高镜头失败，停止校准。")
    return ok


def _align(runtime: Runtime, direction: str, value: float | str, expired: Callable[[], bool]) -> bool:
    level = ALIGNMENT_LEVELS.get("0" if value == 0 else str(value))
    if level is None or not _raise_camera(runtime, expired):
        return False
    line_tol, grid_tol, player_step = level
    if direction == "align_line":
        return align_white_line(runtime, expired, tolerance=line_tol)
    if direction == "align_grid":
        return align_tile_grid(runtime, expired, tolerance=grid_tol)
    return align_player(runtime, expired, step=player_step)


def _turn_scale() -> float:
    return _load_saved_yaw_px_per_deg() or _TURN_PX_PER_DEG


def _visit(runtime: Runtime, direction: str, target: str, expired: Callable[[], bool]) -> bool:
    if not travel_to_room(runtime, target, expired):
        return False
    if direction == "neighbor_room":
        return True
    if not back_out_of_room(runtime, expired) or runtime.stopped or expired():
        return False
    if not turn_from_exit(runtime, expired, _turn_scale()):
        return False
    runtime.log("米友家装定位完成。")
    return True


def _run_step(runtime: Runtime, step: MovementStep, expired: Callable[[], bool], task_id: int | None) -> bool:
    direction, value = step
    if direction == "switch_tool":
        return isinstance(value, str) and switch_tool(runtime, value, expired)
    if direction == "fish_forward":
        from maapetit.agent.action.forward_fishing import fish_forward

        return fish_forward(runtime, expired, task_id)
    if direction in ROOM_ACTIONS:
        return isinstance(value, str) and _visit(runtime, direction, value, expired)
    if direction in ALIGNMENTS:
        return _align(runtime, direction, value, expired)
    if isinstance(value, str):
        return False
    if direction in DOORS:
        return use_door(runtime, direction, expired)
    if direction in CHAIR_KEYS:
        # One tap triggers the animation. Never hold movement during it.
        return runtime.press_key(CHAIR_KEYS[direction], post_delay=CHAIR_ANIMATION_SECONDS)
    if direction in TURNS:
        degrees = -value if direction == "turn_left" else value
        return turn_camera(runtime, degrees, expired, _turn_scale())
    if direction == "wait":
        runtime.sleep(value)
        return True
    return direction in HOLD_KEYS and runtime.hold_key(HOLD_KEYS[direction], value)


def run_movement_steps(
    runtime: Runtime,
    steps: tuple[MovementStep, ...],
    *,
    expired: Callable[[], bool] = _no_deadline,
    task_id: int | None = None,
) -> bool:
    """Execute custom actions in order, stopping on deadline or failure."""
    for step in steps:
        if expired() or runtime.stopped:
            return False
        if not _run_step(runtime, step, expired, task_id):
            return False
    return not (expired() or runtime.stopped)
