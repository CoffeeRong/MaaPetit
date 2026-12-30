"""L3 Navigation V2 实机执行原语：PitchLock、ReversibleCamera、GroundMotion、StepSequenceExecutor、UnstuckService。

严格遵循 ``agent/next/`` 分层约束：本模块属于 L3，只导入 L2 (``nav_localizer``, ``nav_perception``) 与
L3 (``nav_twin``) 及纯契约，绝不接触 ``Runtime`` 或 L1。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

from maapetit.agent.navigation.v2_contracts import (
    CameraReceipt,
    CellId,
    CollisionAssessment,
    CollisionState,
    FixReason,
    GridPoint,
    KeyMask,
    MotionEvent,
    MotionEventKind,
    MotionPhase,
    NavEdge,
    NavGridSnapshot,
    NavPlanError,
    PositionFix,
    RescueIntent,
    RescueText,
    RouteSegment,
    ScreenMetricProfile16x9,
    SegmentKind,
    StepJumpTriggerRecord,
    StepSequenceResult,
)
from maapetit.agent.next.l2.nav_localizer import (
    MapLocalizationContext,
    NavPerceptionBus,
    TwoStageMapLocalizer,
)
from maapetit.agent.next.l2.nav_perception import CollisionClassifier
from maapetit.agent.next.l3.nav_twin import MotionModel, NavigationDigitalTwin
from maapetit.agent.task_control import TaskStopped


@dataclass(frozen=True, slots=True)
class PitchLockResult:
    verified: bool
    total_steps_sent: int
    failure_reason: str | None = None


class PitchLock:
    """将第三人称镜头俯仰角压至顶视基准（16:9），避免斜视角扭曲地面光流。"""

    def __init__(self, bus: NavPerceptionBus, twin: NavigationDigitalTwin, *, steps: int = 5, dy_step: int = 180) -> None:
        self._bus = bus
        self._twin = twin
        self.steps = max(1, int(steps))
        self.dy_step = int(dy_step)

    def lock(self) -> PitchLockResult:
        self._bus.admit_action()
        sent = 0
        for _ in range(self.steps):
            if self._bus.stopped:
                raise TaskStopped("任务已停止")
            if self._bus.focus_lost:
                return PitchLockResult(False, sent, "FocusLost")
            if not self._bus.send_relative_camera(0, self.dy_step):
                return PitchLockResult(False, sent, "PitchSendFailed")
            sent += 1
            self._bus.wait_slice(0.03)
        self._bus.wait_slice(0.08)
        if self._bus.focus_lost:
            return PitchLockResult(False, sent, "FocusLost")
        cur = self._twin.current
        self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.PITCH_LOCKED))
        return PitchLockResult(True, sent, None)


class ReversibleCamera:
    """栈式可逆水平转镜器（对齐 BPP ReversibleCamera）。

    硬不变量：
    - ``Turn`` 记录每步实际下发 ``sent_dx`` 并压入 LIFO 栈；
    - ``Restore`` 逆序发送 ``-dx``，保证正常完成后 ``turn.net_dx + restore.net_dx == 0``；
    - 中途停止/取消时 **绝不反向补偿**，只将 ``north_trusted`` 置 False。
    """

    def __init__(
        self,
        bus: NavPerceptionBus,
        twin: NavigationDigitalTwin | None = None,
        *,
        settle_seconds: float | None = None,
    ) -> None:
        self._bus = bus
        self._twin = twin
        self._settle_s = (
            float(settle_seconds)
            if settle_seconds is not None
            else bus.profile.camera_settle_ms / 1000.0
        )
        self._stack: list[CameraReceipt] = []
        self._next_id: int = 0
        self.north_trusted: bool = True
        self.cumulative_net_dx: int = 0

    @property
    def pending_depth(self) -> int:
        return len(self._stack)

    @property
    def yaw_interval_ms(self) -> float:
        return self._bus.profile.yaw_interval_ms

    @staticmethod
    def plan_steps(delta_deg: float, profile: ScreenMetricProfile16x9) -> tuple[int, ...]:
        if not math.isfinite(delta_deg):
            raise ValueError("delta_deg must be finite")
        dpp = max(1e-4, float(profile.deg_per_mouse_px))
        total_dx = int(round((float(delta_deg) / dpp) * int(profile.yaw_sign)))
        if total_dx == 0:
            return ()
        max_step = max(1, int(profile.max_step_dx))
        sign = 1 if total_dx > 0 else -1
        rem = abs(total_dx)
        steps: list[int] = []
        while rem > 0:
            chunk = min(max_step, rem)
            steps.append(sign * chunk)
            rem -= chunk
        return tuple(steps)

    def turn(self, delta_deg: float) -> CameraReceipt:
        self._bus.admit_action()
        steps = self.plan_steps(delta_deg, self._bus.profile)
        before_deg = self._twin.current.state.camera_offset_from_north_deg if self._twin is not None else 0.0
        self._next_id += 1
        rid = self._next_id
        if not steps:
            rec = CameraReceipt(rid, before_deg, (), self._bus.profile.profile_id, delta_deg, True)
            self._stack.append(rec)
            return rec

        sent, completed = self._execute_steps(steps)
        rec = CameraReceipt(rid, before_deg, sent, self._bus.profile.profile_id, delta_deg, completed)
        if not completed:
            self.north_trusted = False
            if self._bus.stopped:
                raise TaskStopped("任务已停止")
            raise RuntimeError("CameraTurnInterrupted")
        self._stack.append(rec)
        return rec

    def face_forward(self, *, probe: bool = False) -> None:
        """Align body to the view. A longer walk needs separately verified clearance."""
        self._bus.admit_action()
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if self._stack or self._bus.focus_lost:
            raise NavPlanError("FocusLost")
        if not self._bus.tap_key_mask(KeyMask.W, hold_ms=480.0 if probe else 60.0):
            raise NavPlanError("InputRejected")
        self._bus.wait_slice(0.45 if probe else 0.24)
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if self._bus.focus_lost:
            raise NavPlanError("FocusLost")

    def align_north(self, measured_yaw: float) -> None:
        """Turn along the shortest arc. The first safe displacement verifies the result."""
        self._bus.admit_action()
        if self._stack or self._twin is None or not math.isfinite(measured_yaw):
            raise NavPlanError("HeadingUnconfirmed")
        steps = self.plan_steps((180.0 - measured_yaw) % 360.0 - 180.0, self._bus.profile)
        sent, completed = self._execute_steps(steps) if steps else ((), True)
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if not completed or self._bus.focus_lost:
            self.north_trusted = False
            raise NavPlanError("HeadingUnconfirmed")
        actual = (measured_yaw + sum(sent) * self._bus.profile.deg_per_mouse_px * self._bus.profile.yaw_sign) % 360.0
        self._twin.apply(MotionEvent(
            self._twin.current.seq + 1, self._bus.now_ms(), MotionEventKind.CAMERA_REFERENCE,
            camera_yaw_deg=actual,
        ))

    def restore(self, receipt: CameraReceipt) -> CameraReceipt:
        if not self._stack or self._stack[-1].receipt_id != receipt.receipt_id:
            raise RuntimeError("Camera restore must follow strict LIFO stack order")
        before_deg = self._twin.current.state.camera_offset_from_north_deg if self._twin is not None else 0.0
        rev_steps = tuple(-dx for dx in reversed(receipt.sent_dx))
        self._next_id += 1
        rid = self._next_id
        if not rev_steps:
            self._stack.pop()
            return CameraReceipt(rid, before_deg, (), receipt.profile_id, -receipt.requested_deg, True)

        sent, completed = self._execute_steps(rev_steps)
        if not completed:
            self.north_trusted = False
            if self._bus.stopped:
                raise TaskStopped("任务已停止")
            raise RuntimeError("CameraRestoreInterrupted")
        self._stack.pop()
        return CameraReceipt(rid, before_deg, sent, receipt.profile_id, -receipt.requested_deg, True)

    def restore_to_depth(self, target_depth: int = 0) -> list[CameraReceipt]:
        restored: list[CameraReceipt] = []
        while len(self._stack) > max(0, int(target_depth)):
            if self._bus.stopped:
                self.north_trusted = False
                break
            top = self._stack[-1]
            restored.append(self.restore(top))
        return restored

    def _execute_steps(self, steps: tuple[int, ...]) -> tuple[tuple[int, ...], bool]:
        sent: list[int] = []
        interval_s = max(0.002, self._bus.profile.yaw_interval_ms / 1000.0)
        for dx in steps:
            if self._bus.stopped or self._bus.focus_lost:
                return (tuple(sent), False)
            if not self._bus.send_relative_camera(int(dx), 0):
                return (tuple(sent), False)
            sent.append(int(dx))
            self.cumulative_net_dx += int(dx)
            if self._twin is not None:
                cur = self._twin.current
                self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.CAMERA_DX, camera_dx=float(dx)))
            self._bus.wait_slice(interval_s)
        if self._settle_s > 0.0 and not self._bus.stopped:
            self._bus.wait_slice(self._settle_s)
        return (tuple(sent), not self._bus.stopped and not self._bus.focus_lost)


@dataclass(frozen=True)
class GroundMotionResult:
    completed: bool
    assessment: CollisionAssessment
    held_ms: float
    pre_turn_executed: bool
    paused_for_focus: bool = False
    target_ms: float = 0.0
    samples: int = 0
    released_ms: int = 0

    @property
    def overran(self) -> bool:
        return self.target_ms > 0 and self.held_ms - self.target_ms > 60


class GroundTrace:
    """Completed inputs since one measured fix. Only the next fix proves progress."""

    def __init__(self) -> None:
        self._edges: list[NavEdge] = []
        self._continuous = True
        self._normal_stride = True

    def record(self, segment: RouteSegment, *, overran: bool = False) -> None:
        if segment.kind not in (SegmentKind.AXIS, SegmentKind.DIAGONAL45, SegmentKind.STAIR):
            if self._edges or segment.kind.changes_level:
                self._continuous = False
            return
        if overran or not segment.edges or segment.kind is SegmentKind.STAIR:
            self._continuous = False
        if segment.passage.cautious or segment.keys.gait_only:
            self._normal_stride = False
        self._edges.extend(segment.edges)

    def departure(self) -> NavEdge | None:
        return self._edges[0] if self._edges else None

    def can_calibrate(self) -> bool:
        return bool(self._edges) and self._continuous and self._normal_stride

    def approach(self) -> NavEdge | None:
        """A landing or a multi-cell hold cannot substitute for the last dry step."""
        if self._continuous and len(self._edges) == 1 and self._edges[0].kind is SegmentKind.AXIS:
            return self._edges[0]
        return None

    def exit_after_progress(self, origin: CellId, current: CellId) -> NavEdge | None:
        """A speed change can split a straight walk. Reject turns, gaps and repeated passages."""
        if not self._continuous or not self._edges or origin == current:
            return None
        step = self._edges[0].dst
        dx, dy = step.col - origin.col, step.row - origin.row
        if max(abs(dx), abs(dy)) != 1:
            return None
        kind = SegmentKind.DIAGONAL45 if dx and dy else SegmentKind.AXIS
        expected = origin
        contact = None
        for edge in self._edges:
            if (edge.kind != kind or edge.src != expected or edge.dst.layer != origin.layer
                    or edge.dst.col != expected.col + dx or edge.dst.row != expected.row + dy):
                return None
            if expected == current:
                contact = edge
            expected = edge.dst
        return contact


class GroundMotion:
    """地面分段执行器（Axis / Diagonal45 / Stair / Face），同步喂给数字孪生并监测光流碰撞。"""

    def __init__(
        self,
        bus: NavPerceptionBus,
        twin: NavigationDigitalTwin,
        *,
        classifier: CollisionClassifier | None = None,
        flow_poll_s: float = 0.09,
        settle_after_stop_s: float = 0.03,
    ) -> None:
        self._bus = bus
        self._twin = twin
        self._classifier = classifier or CollisionClassifier()
        self._flow_poll_s = max(0.03, float(flow_poll_s))
        self._settle_s = max(0.0, float(settle_after_stop_s))
        self._capture_reserve_ms = 150

    @property
    def inputs_released(self) -> bool:
        own = self._bus.read_ownership()
        return (
            self._twin.current.state.active_keys == KeyMask.NONE
            and own.owned_keys == 0
            and own.owned_buttons == 0
            and own.in_flight == 0
            and not own.release_fault
        )

    def settle(self) -> bool:
        if not self.inputs_released:
            self._bus.release_all()
        if not self.inputs_released:
            return False
        if self._settle_s > 0.0:
            self._bus.wait_slice(self._settle_s)
        cur = self._twin.current
        if cur.phase is not MotionPhase.IDLE:
            self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.SETTLED))
        return self._twin.current.phase is MotionPhase.IDLE

    def execute_segment(self, segment: RouteSegment) -> GroundMotionResult:
        self._bus.admit_action()
        free = CollisionAssessment(CollisionState.FREE, 1.0, 0.0, 0.0, 0, 0, 0, 0, "Free")
        if segment.kind is SegmentKind.FACE:
            pulsed = False
            if segment.keys != KeyMask.NONE and segment.hold_ms > 0:
                pulsed = self._bus.tap_key_mask(segment.keys.direction_only, hold_ms=segment.hold_ms)
                if not pulsed:
                    raise NavPlanError("InputRejected")
                heading = MotionModel.heading_deg(segment.keys, self._twin.current.state.camera_yaw_deg)
                if heading is not None:
                    cur = self._twin.current
                    self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.DOWN, segment.keys.direction_only))
                    self._twin.apply(MotionEvent(cur.seq + 2, self._bus.now_ms(), MotionEventKind.UP, segment.keys.direction_only, dt_seconds=0.0))
            return GroundMotionResult(True, free, segment.hold_ms if pulsed else 0.0, pulsed)

        if segment.kind not in (SegmentKind.AXIS, SegmentKind.DIAGONAL45, SegmentKind.STAIR):
            raise ValueError(f"Unsupported ground segment kind: {segment.kind}")

        frame = self._twin.current
        distance = segment.distance_from(frame.state, self._twin.grid.metadata.spec.meters_per_cell)
        timing = self._twin.ground_timing(segment.keys, distance)
        pre_turned = False
        if timing.pre_turn_ms > 0.0:
            pre_turned = self._bus.tap_key_mask(segment.keys.direction_only, hold_ms=timing.pre_turn_ms)
            if not pre_turned:
                raise NavPlanError("InputRejected")
            self._bus.wait_slice(0.02)

        target_s = timing.hold_s
        if target_s <= 0.0:
            return GroundMotionResult(True, free, 0.0, pre_turned)

        self._classifier.reset()
        self._bus.reset_ground_flow(self._bus.capture_frame())
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if self._bus.focus_lost:
            raise NavPlanError("FocusLost")
        latest = free
        collided = paused_focus = False
        poll_ms = max(1, round(1000 * self._flow_poll_s * (0.65 if segment.passage.cautious else 1.0)))
        target_ms = target_s * 1000
        samples = 0
        accounted_s = 0.0
        started = self._bus.now_ms()
        deadline = started + math.ceil(target_ms)
        try:
            if not self._bus.key_down_mask(segment.keys):
                raise NavPlanError("InputRejected")
            self._twin.apply(MotionEvent(self._twin.current.seq + 1, started, MotionEventKind.DOWN, segment.keys))
            # Sampling, publishing and scheduler delays all consume the same key lease.
            # Reserve the tail for release, even on a slow capture backend.
            while (remaining := deadline - self._bus.now_ms()) > 0:
                if self._bus.stopped:
                    raise TaskStopped("任务已停止")
                if self._bus.focus_lost:
                    paused_focus = True
                    break
                self._bus.wait_slice(min(poll_ms, remaining) / 1000)
                if self._bus.stopped:
                    raise TaskStopped("任务已停止")
                if self._bus.focus_lost:
                    paused_focus = True
                    break
                before = self._bus.now_ms()
                if deadline - before < self._capture_reserve_ms:
                    continue
                obs = self._bus.sample_ground_flow(segment.keys, deadline - 60)
                samples += 1
                now = self._bus.now_ms()
                elapsed_s = (now - started) / 1000
                latest = self._classifier.observe(obs, elapsed_moving_seconds=elapsed_s)
                if latest.state in (CollisionState.WALL_STOP, CollisionState.SLIDE, CollisionState.STUCK):
                    collided = True
                    break
                if deadline - now >= 60:
                    moving_s = max(0.0, elapsed_s - timing.delay_s)
                    self._twin.apply(MotionEvent(
                        self._twin.current.seq + 1, now, MotionEventKind.TICK, segment.keys,
                        dt_seconds=moving_s - accounted_s,
                    ))
                    accounted_s = moving_s
                cost_ms = self._bus.now_ms() - before
                self._capture_reserve_ms = max(150, cost_ms + 50, self._capture_reserve_ms - 10)
        finally:
            released = self._bus.key_up_mask(segment.keys)
            up = self._bus.now_ms()
            held_ms = max(0, up - started)
            # Preserve the sub-millisecond planned value only at the rounded deadline.
            actual_s = target_s if up == deadline else held_ms / 1000
            self._twin.apply(MotionEvent(
                self._twin.current.seq + 1, up, MotionEventKind.UP, segment.keys,
                dt_seconds=max(0.0, actual_s - timing.delay_s - accounted_s),
            ))
            if collided:
                self._twin.apply(MotionEvent(self._twin.current.seq + 1, up, MotionEventKind.CONTACT))

        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if not released:
            raise NavPlanError("ReleaseFault")
        paused_focus = paused_focus or self._bus.focus_lost
        self._bus.checkpoint("Contact" if collided and not paused_focus else "")
        return GroundMotionResult(
            completed=not collided and not paused_focus and up >= deadline,
            assessment=latest,
            held_ms=held_ms,
            pre_turn_executed=pre_turned,
            paused_for_focus=paused_focus,
            target_ms=target_ms,
            samples=samples,
            released_ms=up,
        )


@dataclass(frozen=True)
class StepExecutorOptions:
    poll_interval_s: float = 0.04
    prompt_appear_timeout_s: float = 2.0
    dark_confirm_timeout_s: float = 1.2
    relit_timeout_s: float = 1.6
    jump_animation_s: float = 0.90
    space_hold_ms: float = 55.0


class StepSequenceExecutor:
    """单/双台阶跳跃闭环状态机（出现 → 按空格 → 消失确认 → 双台阶重亮确认 → 落地提交；全程 0 开 M 图）。"""

    def __init__(
        self,
        bus: NavPerceptionBus,
        twin: NavigationDigitalTwin,
        *,
        options: StepExecutorOptions | None = None,
    ) -> None:
        self._bus = bus
        self._twin = twin
        self.options = options or StepExecutorOptions()

    def execute_segment(self, segment: RouteSegment) -> StepSequenceResult:
        self._bus.admit_action()
        if segment.kind not in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
            raise ValueError(f"Unsupported step segment kind: {segment.kind}")
        expected_steps = 2 if segment.kind is SegmentKind.DOUBLE_STEP else 1
        dir_keys = segment.keys.direction_only
        landing_cell = segment.landing_cell()
        opt = self.options
        triggers: list[StepJumpTriggerRecord] = []
        fired = 0
        dark_since_last = True
        last_down_ms: int | None = None
        start_ms = self._bus.now_ms()
        total_timeout_s = opt.prompt_appear_timeout_s + expected_steps * (opt.dark_confirm_timeout_s + opt.relit_timeout_s)

        failure_code: str | None = None
        evidence = ""
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if self._bus.focus_lost:
            raise NavPlanError("FocusLost")
        try:
            cur = self._twin.current
            if not self._bus.key_down_mask(dir_keys):
                raise NavPlanError("InputRejected")
            self._twin.apply(MotionEvent(cur.seq + 1, start_ms, MotionEventKind.DOWN, dir_keys))
            while True:
                if self._bus.stopped:
                    raise TaskStopped("任务已停止")
                if self._bus.focus_lost:
                    raise NavPlanError("FocusLost")
                if last_down_ms is None:
                    cutoff = start_ms + round(opt.prompt_appear_timeout_s * 1000)
                    timeout_code = "PromptNotAppeared"
                elif not dark_since_last:
                    cutoff = last_down_ms + round(opt.dark_confirm_timeout_s * 1000)
                    timeout_code = "PromptDidNotDisappear"
                else:
                    cutoff = last_down_ms + round(opt.relit_timeout_s * 1000)
                    timeout_code = "SecondPromptNotAppeared"
                cutoff = min(cutoff, start_ms + round(total_timeout_s * 1000))
                if self._bus.now_ms() >= cutoff:
                    failure_code = timeout_code
                    evidence = f"elapsed={self._bus.now_ms() - start_ms}ms,fired={fired}"
                    break
                frame = self._bus.sample_jump_prompt(cutoff)
                if self._bus.stopped:
                    raise TaskStopped("任务已停止")
                if self._bus.focus_lost:
                    raise NavPlanError("FocusLost")
                now_ms = self._bus.now_ms()
                # Missing frames cannot confirm that a prompt went dark. Also
                # ignore a positive result returned after the approach timeout.
                if now_ms >= cutoff or frame is None:
                    failure_code = timeout_code if frame is not None else "PromptUnavailable"
                    evidence = f"elapsed={now_ms - start_ms}ms,fired={fired}"
                    break
                present, score = frame

                if fired > 0 and not dark_since_last and not present:
                    dark_since_last = True
                    last = triggers[-1]
                    triggers[-1] = StepJumpTriggerRecord(
                        last.step_index, last.prompt_score, last.down_ms, last.up_ms,
                        disappeared_confirmed=True, relit_confirmed=last.relit_confirmed,
                    )
                    if fired >= expected_steps:
                        break

                if present and dark_since_last and fired < expected_steps:
                    relit = fired > 0
                    down_ms = self._bus.now_ms()
                    if not self._bus.tap_key_mask(KeyMask.SPACE, hold_ms=opt.space_hold_ms):
                        raise NavPlanError("InputRejected")
                    up_ms = self._bus.now_ms()
                    fired += 1
                    dark_since_last = False
                    last_down_ms = down_ms
                    triggers.append(StepJumpTriggerRecord(fired, score, down_ms, up_ms, False, relit))
                    cur = self._twin.current
                    self._twin.apply(MotionEvent(cur.seq + 1, down_ms, MotionEventKind.JUMP_START))

                self._bus.wait_slice(min(opt.poll_interval_s, max(0, cutoff - self._bus.now_ms()) / 1000))
        finally:
            released = self._bus.key_up_mask(dir_keys)
            cur = self._twin.current
            self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.UP, dir_keys, dt_seconds=0.0))

        if not released:
            raise NavPlanError("ReleaseFault")
        if self._bus.stopped:
            raise TaskStopped("任务已停止")

        if failure_code is not None:
            cur = self._twin.current
            if cur.phase is MotionPhase.JUMPING:
                self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.CONTACT))
            return StepSequenceResult(
                succeeded=False,
                failure_code=failure_code,
                expected_steps=expected_steps,
                executed_steps=fired,
                triggers=tuple(triggers),
                map_opens=0,
                evidence=evidence,
            )

        if last_down_ms is not None:
            since_last = max(0.0, (self._bus.now_ms() - last_down_ms) / 1000.0)
            rem_anim = max(0.0, opt.jump_animation_s - since_last)
            if rem_anim > 0.0 and not self._bus.stopped:
                self._bus.wait_slice(rem_anim)

        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        if self._bus.focus_lost:
            raise NavPlanError("FocusLost")
        if landing_cell is not None:
            cur = self._twin.current
            self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.LANDED, landing=landing_cell))

        ok = fired == expected_steps and all(t.disappeared_confirmed for t in triggers)
        return StepSequenceResult(
            succeeded=ok,
            failure_code=None if ok else "StepUnconfirmed",
            expected_steps=expected_steps,
            executed_steps=fired,
            triggers=tuple(triggers),
            map_opens=0,
            evidence=f"steps={fired}/{expected_steps},mapOpens=0",
        )


@dataclass(frozen=True, slots=True)
class RescueResult:
    text: RescueText
    confirmed: bool
    hud_ready: bool
    position_invalidated: bool
    next_probe_at_ms: int | None
    evidence: str


class UnstuckService:
    """16:9 手机「脱离卡死」与正北重置宏（带冷却记录，对齐 BPP UnstuckService）。"""

    # 16:9 (1280x720) 手机界面脱离卡死按钮与对话推进/确认点位
    _UNSTUCK_ICON_16X9: tuple[int, int] = (1130, 560)
    _DIALOG_ADVANCE_16X9: tuple[int, int] = (640, 620)
    _DIALOG_CONFIRM_16X9: tuple[int, int] = (780, 480)
    _COOLING_HINT_MS: int = 58_000

    def __init__(self, bus: NavPerceptionBus, twin: NavigationDigitalTwin) -> None:
        self._bus = bus
        self._twin = twin
        self._last_cooling_until_ms: int | None = None

    def unstuck(self, intent: RescueIntent) -> RescueResult:
        self._bus.admit_action()
        if self._bus.stopped:
            raise TaskStopped("任务已停止")
        # ESC 打开手机
        self._bus.tap_key_mask(KeyMask.ESC, hold_ms=55.0)
        self._bus.wait_slice(0.85)
        if self._bus.stopped:
            raise TaskStopped("任务已停止")

        self._bus.tap_point_16x9(*self._UNSTUCK_ICON_16X9, post_delay=1.2)
        text = self._bus.read_rescue_dialog()
        if text is RescueText.COOLING:
            self._bus.tap_point_16x9(*self._DIALOG_ADVANCE_16X9, post_delay=0.35)
            self._bus.tap_key_mask(KeyMask.ESC, hold_ms=55.0)
            self._bus.wait_slice(0.4)
            next_probe = self._bus.now_ms() + self._COOLING_HINT_MS
            self._last_cooling_until_ms = next_probe
            return RescueResult(RescueText.COOLING, False, True, False, next_probe, "rescue_cooling")

        if text is RescueText.UNKNOWN:
            self._bus.tap_key_mask(KeyMask.ESC, hold_ms=55.0)
            self._bus.wait_slice(0.4)
            return RescueResult(RescueText.UNKNOWN, False, True, False, None, "dialog_unknown")

        if intent is RescueIntent.INSPECT:
            self._bus.tap_key_mask(KeyMask.ESC, hold_ms=55.0)
            return RescueResult(text, False, True, False, None, f"inspect:{text.value}")

        # 推进并点击确认
        self._bus.tap_point_16x9(*self._DIALOG_ADVANCE_16X9, post_delay=0.5)
        self._bus.tap_point_16x9(*self._DIALOG_CONFIRM_16X9, post_delay=1.2)
        cur = self._twin.current
        self._twin.apply(MotionEvent(cur.seq + 1, self._bus.now_ms(), MotionEventKind.NORTH_RESET))
        return RescueResult(
            text=text,
            confirmed=True,
            hud_ready=True,
            position_invalidated=(text is RescueText.ENTRANCE),
            next_probe_at_ms=None,
            evidence=f"confirmed:{text.value}",
        )


class NavLiveDriver:
    """L3 面向 L4 的统一执行外观（屏蔽 L2 细节，保持 L4 仅导入 L3）。"""

    def __init__(
        self,
        bus: NavPerceptionBus,
        *,
        localizer: TwoStageMapLocalizer | None = None,
    ) -> None:
        self._bus = bus
        self._last_open_count = 0
        self._supplied_locator = localizer
        self._localizer = localizer

    @property
    def stopped(self) -> bool:
        return self._bus.stopped

    @property
    def focus_lost(self) -> bool:
        return self._bus.focus_lost

    def now_ms(self) -> int:
        return self._bus.now_ms()

    def log(self, message: str) -> None:
        self._bus.log(message)

    def wait_slice(self, seconds: float) -> None:
        self._bus.wait_slice(seconds)

    def set_calibration(self, deg_per_mouse_px: float) -> None:
        self._bus.set_calibration(deg_per_mouse_px)

    def read_ownership(self) -> tuple[int, int, int, bool]:
        own = self._bus.read_ownership()
        return (own.owned_keys, own.owned_buttons, own.in_flight, own.release_fault)

    def release_all(self) -> tuple[int, int, int, bool]:
        own = self._bus.release_all()
        return (own.owned_keys, own.owned_buttons, own.in_flight, own.release_fault)

    def bind_map_context(self, map_ctx: MapLocalizationContext, *, verify: Callable[[], None]) -> None:
        self._bus.begin_session(verify)
        self._localizer = self._supplied_locator or TwoStageMapLocalizer(self._bus, map_ctx)

    def end_session(self) -> None:
        self._bus.end_session()
        self._last_open_count = self.map_open_count
        self._localizer = self._supplied_locator

    def record_frames(self, run: Path | None) -> None:
        self._bus.record_frames(run)

    def finish_frames(self, stage: str) -> None:
        self._bus.checkpoint(stage)
        self._bus.record_frames(None)

    @property
    def has_localizer(self) -> bool:
        return self._localizer is not None

    @property
    def map_open_count(self) -> int:
        return self._localizer.map_open_count if self._localizer is not None else self._last_open_count

    def locate(self, grid: NavGridSnapshot, reason: FixReason, *, predicted: GridPoint | None = None) -> PositionFix | None:
        if self._localizer is None:
            return None
        self._bus.checkpoint(f"BeforeFix-{reason.name}")
        self._bus.admit_action()
        fix = self._localizer.locate(grid, reason, predicted=predicted)
        self._bus.admit_action()
        return fix

    def build_pitch_lock(self, twin: NavigationDigitalTwin) -> PitchLock:
        return PitchLock(self._bus, twin)

    def build_camera(self, twin: NavigationDigitalTwin) -> ReversibleCamera:
        return ReversibleCamera(self._bus, twin)

    def build_ground_motion(self, twin: NavigationDigitalTwin) -> GroundMotion:
        return GroundMotion(self._bus, twin)

    def build_step_executor(self, twin: NavigationDigitalTwin) -> StepSequenceExecutor:
        return StepSequenceExecutor(self._bus, twin)

    def build_unstuck(self, twin: NavigationDigitalTwin) -> UnstuckService:
        return UnstuckService(self._bus, twin)

    @staticmethod
    def make_map_context(
        *,
        pano_bgr: Any,
        meta: dict[str, Any],
        tmp_dir: Any,
        island_id: str,
        planet_name: str,
        self_name: str = "",
        terrain_height: Any = None,
        terrain_code: Any = None,
        resolution_px: float = 16.0,
        world_grid: Any = None,
        search_hint: tuple[float, float] | None = None,
    ) -> MapLocalizationContext:
        return MapLocalizationContext(
            pano_bgr=pano_bgr,
            meta=meta,
            tmp_dir=tmp_dir,
            island_id=island_id,
            planet_name=planet_name,
            self_name=self_name,
            terrain_height=terrain_height,
            terrain_code=terrain_code,
            resolution_px=resolution_px,
            world_grid=world_grid,
            search_hint=search_hint,
        )


__all__ = [
    "GroundMotion",
    "GroundMotionResult",
    "NavLiveDriver",
    "PitchLock",
    "PitchLockResult",
    "RescueResult",
    "ReversibleCamera",
    "StepExecutorOptions",
    "StepSequenceExecutor",
    "UnstuckService",
]
