"""Fish a single forward-facing sector without starting a patrol."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

from maapetit.agent.action.movement_tools import switch_tool
from maapetit.agent.action.pond_fishing import PondFishing
from maapetit.agent.action.pond_route import Lost, PondAborted
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.inland_ai import get_inland_segmenter
from maapetit.agent.inland_fishing_vision import INLAND_AT_SHORE_READY_MIN_Y
from maapetit.agent.navigation.motion import pitch_to_top_down
from maapetit.agent.task_control import TaskStopped


# Match the stationary inland caster's nearest-to-horizon row. Distant water
# or a sky reflection alone must not complete a fishing step.
_LEFT, _RIGHT = 160, 1120
_TOP, _BOTTOM = int(INLAND_AT_SHORE_READY_MIN_Y), 420
_EMPTY_SCANS = 3
_FAILURE_LIMIT = 3


class _Station:
    """Only expose capture and input to the pond engine, never walking or patrol."""
    def __init__(self, runtime: Runtime, expired: Callable[[], bool]):
        self.rt = runtime
        self.adapter = runtime._foreground_input()
        self.params = {"auto_eat": False, "check_sides": False, "fast_aim": False}
        self.expired = expired
        self.food_watch = None
        self.hold_generation = None

    def capture(self):
        if self.rt.stopped:
            raise TaskStopped("手动停止")
        if self.expired():
            raise PondAborted("行动已超时")
        return self.rt.capture()

    def event(self, text):
        self.rt.log(text, detail=True)


class ForwardFishing(PondFishing):
    label = "前方区域钓鱼"
    patrol_name = "forward"
    water_segmenter = staticmethod(get_inland_segmenter)

    def in_pond(self, fishes, angle=0):
        # Normalized 1280x720 frame. The parent applies bank and reach checks.
        return [fish for fish in fishes if _LEFT <= fish.cx < _RIGHT and _TOP <= fish.cy < _BOTTOM]

    def view_ok(self, frame):
        return frame is not None and bool(frame.size)

    def empty_preview(self, pond):
        return False

    def leave_after_catch(self, pond):
        return False

    def equip(self):
        frame = self.route.capture()
        if self.fv.is_fishing_rod_equipped(frame):
            return
        # Tab is disabled while aiming. Let the pond engine reset an active cast.
        if not self.fv.is_fishing_rod_active(frame):
            switch_tool(self.rt, "rod", self.route.expired)
            if self.rt.stopped:
                raise TaskStopped("手动停止")
            if self.route.expired():
                raise PondAborted("行动已超时")
        # Verify the rod and let the pond engine clear popups or retry equipping.
        super().equip()

    def school_water(self, frame):
        water = super().school_water(frame)
        if water is None or np.count_nonzero(water[_TOP:_BOTTOM, _LEFT:_RIGHT]) < self.min_water_px:
            return None
        # Bank and casting checks still need the full mask, including the shore.
        return water

    def _scan(self):
        frame = self.check_hud()
        if not self.view_ok(frame):
            raise Lost("未读取到游戏画面")
        target = self.confirm("forward", frame)
        return self.observed_water is not None, target

    def _pitch(self, steps, dy):
        if not pitch_to_top_down(self.rt, self.adapter, steps=steps, dy_step=dy, expired=self.route.expired):
            if self.rt.stopped:
                raise TaskStopped("手动停止")
            raise PondAborted("未能调整至俯视视角，停止前方区域钓鱼")

    def run_session(self):
        self.start_session()
        self._pitch(10, 250)
        empty = failures = unreadable = 0
        while not self.rt.stopped and not self.route.expired():
            self.stop.patrol()
            visible, target = self._scan()
            if self.rt.stopped or self.route.expired():
                return False
            if not visible:
                empty = 0
                unreadable += 1
                if unreadable >= _FAILURE_LIMIT:
                    raise Lost("未确认前方水面，请站在岸边面向水域")
                self.rt.sleep(0.45)
                continue
            unreadable = 0
            if not target:
                empty += 1
                if empty >= _EMPTY_SCANS:
                    self.count.stop_reason = f"连续 {_EMPTY_SCANS} 次未发现前方可抛竿的鱼影"
                    return True
                self.rt.sleep(0.55)
                continue
            empty = 0
            fish, confirmed = target
            self.fv.hooked_at = None
            result = self.cast(fish, confirmed)
            if result.status == "stopped" or self.rt.stopped:
                raise TaskStopped("手动停止")
            if result.status in ("stop", "network_failed"):
                raise PondAborted(self.count.stop_reason or "钓鱼已停止")
            if result.status == "caught":
                failures = 0
            else:
                failures += 1
                if result.status == "retry_route":
                    self.skip_out_of_range(fish)
                if failures >= _FAILURE_LIMIT:
                    raise PondAborted(f"连续 {_FAILURE_LIMIT} 次未能完成抛竿或收竿")
                if result.status == "network_recovered":
                    self.equip()
            # Re-establish the same sector after the camera zooms during a cast.
            if self.route.expired() or self.rt.stopped:
                return False
            self._pitch(1, 200)
            self.rt.sleep(0.35)
        return False


def fish_forward(runtime: Runtime, expired: Callable[[], bool], task_id: int | None = None) -> bool:
    if runtime.stopped or expired():
        return False
    try:
        return bool(ForwardFishing(_Station(runtime, expired), task_id).run())
    except TaskStopped:
        raise
    except (Lost, PondAborted) as error:
        runtime.log(f"前方区域钓鱼停止：{error}")
        return False
