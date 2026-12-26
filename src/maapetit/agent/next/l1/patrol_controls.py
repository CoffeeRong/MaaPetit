"""Foreground actions and stable tool services for map jobs, outside all legacy task loops."""
from __future__ import annotations

from maapetit.agent.daily.exploration import DialogueDetector, PICKUP_LABEL_PICK, PickupDetector, PickupHit
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.game_view import display_profile
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.v2_contracts import NavPlanError
from maapetit.agent.stamina import FoodVision, StaminaReady, StaminaService, StaminaStopped, ToolIdlePolicy
from maapetit.agent.task_control import TaskStopped
from maapetit.agent.tree_chopping.vision import TreeChoppingVision, ensure_axe_equipped


class PatrolControls:
    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime
        self._input = runtime._foreground_input()
        self._generation = self._input.generation
        self._food = FoodVision(runtime=runtime)
        self._dialogue = DialogueDetector(
            vertical_scale_fn=lambda: runtime.capture_vertical_scale,
            horizontal_scale_fn=lambda: runtime.capture_horizontal_scale,
        )
        self._pickup = PickupDetector(horizontal_scale_fn=lambda: runtime.capture_horizontal_scale)
        self._axe = TreeChoppingVision(profile=display_profile(runtime.context))

    def guard(self) -> None:
        if self._runtime.stopped:
            raise TaskStopped("任务已停止")
        if self._input.generation != self._generation or not self._input.foreground():
            raise NavPlanError("FocusLost")

    def release(self) -> None:
        self._input.release()
        if self._input.held or self._input.buttons:
            raise NavPlanError("ReleaseFault")

    def ensure_stamina(self, auto_eat: bool) -> None:
        self.guard()
        result = StaminaService(self._runtime, self._food, auto_eat=auto_eat).ensure(
            self.frame(), policy=ToolIdlePolicy(
                is_idle=lambda frame: self._axe.is_tool_visible(frame, runtime=self._runtime),
                dialogue=lambda frame: self._dialogue.detect(frame) is not None,
                release_controls=self._input.release, label="地图巡回",
            ),
        )
        if isinstance(result, StaminaStopped):
            raise TaskStopped("任务已停止")
        if not isinstance(result, StaminaReady):
            raise NavPlanError("StaminaUnavailable")
        self.guard()

    def frame(self) -> Frame:
        self.guard()
        image = self._runtime.capture()
        self.guard()
        return image

    def wait(self, seconds: float) -> None:
        self._runtime.sleep(seconds)
        self.guard()

    def pulse(self, action: str, duration_s: float) -> None:
        self.guard()
        with self._input.pressed(action):
            self._input.wait(duration_s, restore=False)
        self.guard()

    def equip_axe(self) -> None:
        if not self._axe.axe_action_ready or not ensure_axe_equipped(
            self._runtime, self._input, self._axe, frame=self.frame(),
        ) or not self.axe_ready(self.frame()):
            raise NavPlanError("AxeUnavailable")

    def axe_ready(self, frame: Frame) -> bool:
        return self._axe.is_axe_equipped(frame, runtime=self._runtime)

    def can_collect(self) -> bool:
        if not self._pickup.ready:
            return False
        hit = self._pickup.probe(self.frame(), self._runtime, allow_key_fallback=False)
        return isinstance(hit, PickupHit) and hit.label == PICKUP_LABEL_PICK
