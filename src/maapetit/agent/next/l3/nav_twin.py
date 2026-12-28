"""L3 Navigation V2 运动学标定模型与事件驱动数字孪生（``NavigationDigitalTwin``）。

严格遵循 ``agent/next/`` 分层约束：本模块属于 L3，只导入纯契约（侧服务）与标准库，不接触 ``Runtime``。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
import math
import threading

from maapetit.agent.navigation.v2_contracts import (
    CellId,
    KeyMask,
    MotionEvent,
    MotionEventKind,
    MotionPhase,
    NavGridSnapshot,
    PositionFix,
    TwinFrame,
    TwinState,
    angle_unit,
    wrap_180,
    wrap_360,
)


@dataclass(frozen=True, slots=True)
class DriftBounds:
    speed_mps: float = 0.015
    timing_seconds: float = 0.002
    yaw_deg: float = 0.35
    pulse_cells: float = 0.071
    jump_cells: float = 0.05
    calibrated: bool = False


@dataclass(frozen=True)
class MotionProfile:
    """16:9 实测运动学与时间损耗档案（兼容 MaaPetit 与 BPP CN-0.2 标定基准）。"""

    profile_id: str = "16x9-v2"
    walk_mps: float = 2.924
    sprint_mps: float = 4.148
    slow_mps: float = 0.857
    pulse_ms: float = 70.0
    extra_90_ms: float = 211.9
    extra_180_ms: float = 96.4
    deg_per_mouse_px: float = 0.053618
    yaw_sign: int = 1
    jump_seconds: float = 0.95
    prompt_seconds: float = 0.68
    up_interval_s: float = 1.117
    down_interval_s: float = 1.017
    anchor_meters: float = 25.0
    diagonal_penalty_seconds: float = 0.01
    camera_batch_deg: float = 1.07235
    camera_batch_seconds: float = 0.00854
    camera_settle_seconds: float = 0.38
    turn_tolerance_deg: float = 2.0
    walking_drift: DriftBounds = field(default_factory=lambda: DriftBounds(0.015, 0.002, 0.35, 0.071, 0.05))
    running_drift: DriftBounds = field(default_factory=lambda: DriftBounds(0.025, 0.002, 0.45, 0.071, 0.05))
    slow_drift: DriftBounds = field(default_factory=lambda: DriftBounds(0.010, 0.002, 0.30, 0.071, 0.05))

    def gait(self, keys: KeyMask) -> tuple[float, DriftBounds]:
        g = keys.gait_only
        if (g & KeyMask.SHIFT) and (g & KeyMask.CTRL):
            raise ValueError("Conflicting gaits: SHIFT and CTRL")
        if g & KeyMask.SHIFT:
            return (self.sprint_mps, self.running_drift)
        if g & KeyMask.CTRL:
            return (self.slow_mps, self.slow_drift)
        return (self.walk_mps, self.walking_drift)

    def camera_seconds(self, angle_deg: float) -> float:
        a = abs(float(angle_deg))
        if a < 1e-6:
            return 0.0
        return math.ceil(a / max(0.05, self.camera_batch_deg)) * self.camera_batch_seconds + self.camera_settle_seconds

    def jump_duration(self, count: int, *, up: bool = True) -> float:
        base = self.prompt_seconds + self.jump_seconds
        if count >= 2:
            base += max(self.jump_seconds, self.up_interval_s if up else self.down_interval_s)
        return base

    def turn_loss_seconds(self, from_body_deg: float, target_body_deg: float) -> float:
        change = abs(wrap_180(target_body_deg - from_body_deg))
        if change <= self.turn_tolerance_deg:
            return 0.070
        if abs(change - 90.0) <= 25.0:
            return 0.2816
        if abs(change - 180.0) <= 25.0:
            return 0.1701
        return 0.20

    def pre_turn_ms(self, from_body_deg: float, target_body_deg: float) -> float:
        change = abs(wrap_180(target_body_deg - from_body_deg))
        if change <= self.turn_tolerance_deg:
            return 0.0
        if abs(change - 180.0) <= 25.0:
            return self.pulse_ms
        return self.pulse_ms


@dataclass(frozen=True, slots=True)
class GroundTiming:
    pre_turn_ms: float
    delay_s: float
    moving_s: float

    @property
    def hold_s(self) -> float:
        return self.delay_s + self.moving_s


class MotionModel:
    """8 方向 WASD 运动学积分与漂移传播模型（纯函数，无副作用）。"""

    def __init__(self, profile: MotionProfile, *, meters_per_cell: float = 0.6) -> None:
        self.profile = profile
        self.meters_per_cell = max(0.1, float(meters_per_cell))

    @staticmethod
    def direction_offset_deg(keys: KeyMask) -> float | None:
        """WASD 组合相对相机前方的偏移角（度，顺时针正）。无方向键返回 None。"""
        d = keys.direction_only
        fwd = (1 if (d & KeyMask.W) else 0) - (1 if (d & KeyMask.S) else 0)
        right = (1 if (d & KeyMask.D) else 0) - (1 if (d & KeyMask.A) else 0)
        if fwd == 0 and right == 0:
            return None
        return wrap_360(math.degrees(math.atan2(float(right), float(fwd))))

    @staticmethod
    def heading_deg(keys: KeyMask, camera_yaw_deg: float) -> float | None:
        offset = MotionModel.direction_offset_deg(keys)
        if offset is None:
            return None
        return wrap_360(float(camera_yaw_deg) + offset)

    @staticmethod
    def keys_for_world_bearing(world_bearing_deg: float, camera_yaw_deg: float = 0.0) -> KeyMask:
        """将目标世界方位角量化为最近的 8 向 WASD 组合键。"""
        rel = wrap_360(float(world_bearing_deg) - float(camera_yaw_deg))
        sector = int(math.floor((rel + 22.5) / 45.0)) % 8
        table = (
            KeyMask.W,
            KeyMask.W | KeyMask.D,
            KeyMask.D,
            KeyMask.S | KeyMask.D,
            KeyMask.S,
            KeyMask.S | KeyMask.A,
            KeyMask.A,
            KeyMask.W | KeyMask.A,
        )
        return table[sector]

    def ground_timing(self, state: TwinState, keys: KeyMask, distance_m: float) -> GroundTiming:
        """Budget a hold from the latest observed heading, including one startup delay."""
        heading = self.heading_deg(keys, state.camera_yaw_deg)
        if heading is None or distance_m <= 0:
            return GroundTiming(0.0, 0.0, 0.0)
        speed, _ = self.profile.gait(keys)
        pulse = self.profile.pre_turn_ms(state.body_yaw_deg, heading)
        loss = self.profile.turn_loss_seconds(state.body_yaw_deg, heading)
        if pulse and distance_m <= 2 * self.meters_per_cell and not keys.gait_only:
            # The tap already paid part of the turn cost on short corrections.
            loss = max(self.profile.turn_loss_seconds(heading, heading), loss - pulse / 1000)
        return GroundTiming(pulse, loss, distance_m / max(0.1, speed))

    def advance_ground(
        self, state: TwinState, keys: KeyMask, dt_seconds: float, *, new_hold: bool = True,
    ) -> TwinState:
        eff_dt = max(0.0, float(dt_seconds))
        heading = self.heading_deg(keys, state.camera_yaw_deg)
        if heading is None or eff_dt <= 0.0:
            return replace(state, speed_mps=0.0, active_keys=keys)
        speed, drift = self.profile.gait(keys)
        dist_m = speed * eff_dt
        ux, uy = angle_unit(heading)
        dist_cells = dist_m / self.meters_per_cell
        added_drift = (
            (drift.speed_mps * eff_dt + (speed * drift.timing_seconds if new_hold else 0.0)) / self.meters_per_cell
            + dist_cells * math.sin(math.radians(drift.yaw_deg))
        )
        return replace(
            state,
            col=state.col + ux * dist_cells,
            row=state.row + uy * dist_cells,
            body_yaw_deg=heading,
            speed_mps=speed,
            active_keys=keys,
            estimated_drift_cells=state.estimated_drift_cells + max(0.0, added_drift),
        )

    def advance_jump_to(self, state: TwinState, landing: CellId, elevation_m: float) -> TwinState:
        dcol = float(landing.col) - state.col
        drow = float(landing.row) - state.row
        heading = wrap_360(math.degrees(math.atan2(dcol, -drow))) if (abs(dcol) + abs(drow) > 1e-4) else state.body_yaw_deg
        return replace(
            state,
            col=float(landing.col),
            row=float(landing.row),
            layer=int(landing.layer),
            elevation_m=float(elevation_m),
            body_yaw_deg=heading,
            speed_mps=0.0,
            estimated_drift_cells=state.estimated_drift_cells + self.profile.walking_drift.jump_cells,
        )


class NavigationDigitalTwin:
    """事件驱动导航数字孪生（线程安全，同步维护实时预测位姿与漂移）。"""

    def __init__(
        self,
        grid: NavGridSnapshot,
        profile: MotionProfile,
        initial: TwinFrame,
        *,
        on_frame: Callable[[TwinFrame], None] | None = None,
    ) -> None:
        self.grid = grid
        self.profile = profile
        self.model = MotionModel(profile, meters_per_cell=grid.metadata.spec.meters_per_cell)
        self._lock = threading.Lock()
        self._current = initial
        self._new_hold = True
        self._listeners: list[Callable[[TwinFrame], None]] = []
        if on_frame is not None:
            self._listeners.append(on_frame)

    @property
    def current(self) -> TwinFrame:
        with self._lock:
            return self._current

    def ground_timing(self, keys: KeyMask, distance_m: float) -> GroundTiming:
        return self.model.ground_timing(self.current.state, keys, distance_m)

    def observe_stride(self, start: PositionFix, end: PositionFix, predicted: TwinFrame) -> None:
        """Learn only from one long, dry, straight walk between reliable fixes."""
        if start.layer is None or start.layer != end.layer or min(start.score, end.score) < .8:
            return
        dx, dy = predicted.state.col - start.point.col, predicted.state.row - start.point.row
        length = math.hypot(dx, dy)
        if length < 6:
            return
        x, y = end.point.col - start.point.col, end.point.row - start.point.row
        gain = (x * dx + y * dy) / (length * length)
        if abs(x * dy - y * dx) > length * .65 or not .9 <= gain <= 1.1:
            return
        # Both prediction and the next hold must use the same speed. The
        # session's baseline and the persisted calibration stay unchanged.
        with self._lock:
            baseline = self.profile.walk_mps
            speed = self.model.profile.walk_mps * (1 + .35 * (gain - 1))
            speed = min(baseline * 1.06, max(baseline * .94, speed))
            self.model = MotionModel(replace(self.profile, walk_mps=speed), meters_per_cell=self.model.meters_per_cell)

    def subscribe(self, listener: Callable[[TwinFrame], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

    def set_overlay_version(self, version: int) -> TwinFrame:
        with self._lock:
            self._current = replace(self._current, overlay_version=int(version))
            return self._current

    def apply(self, event: MotionEvent) -> TwinFrame:
        with self._lock:
            cur = self._current
            st = cur.state
            mono_ms = max(cur.mono_ms, int(event.mono_ms))
            dt_s = float(event.dt_seconds) if event.dt_seconds is not None else max(0.0, (mono_ms - cur.mono_ms) / 1000.0)
            phase = cur.phase
            pos_valid = cur.position_valid
            north_trusted = cur.north_trusted
            pitch_locked = cur.pitch_locked
            body_known = cur.body_known

            if event.kind is MotionEventKind.DOWN:
                self._new_hold = True
                st = replace(st, active_keys=event.keys)
                heading = self.model.heading_deg(event.keys, st.camera_yaw_deg)
                if heading is not None:
                    speed, _ = self.model.profile.gait(event.keys)
                    st = replace(st, body_yaw_deg=heading, speed_mps=speed)
                    body_known = True
                    phase = MotionPhase.MOVING
            elif event.kind in (MotionEventKind.TICK, MotionEventKind.UP):
                if phase is MotionPhase.MOVING and st.active_keys.direction_only != KeyMask.NONE and dt_s > 0:
                    # One timing uncertainty per physical hold, independent of capture cadence.
                    st = self.model.advance_ground(st, st.active_keys, dt_s, new_hold=self._new_hold)
                    self._new_hold = False
                    st = self._clamp_and_update_elevation(st)
                if event.kind is MotionEventKind.UP:
                    remaining = st.active_keys & (~event.keys)
                    st = replace(st, active_keys=remaining, speed_mps=0.0 if remaining.direction_only == KeyMask.NONE else st.speed_mps)
                    if remaining.direction_only == KeyMask.NONE and phase is MotionPhase.MOVING:
                        phase = MotionPhase.IDLE
            elif event.kind is MotionEventKind.CAMERA_DX:
                delta_deg = float(event.camera_dx) * float(self.profile.deg_per_mouse_px) * int(self.profile.yaw_sign)
                new_yaw = wrap_360(st.camera_yaw_deg + delta_deg)
                new_off = wrap_180(st.camera_offset_from_north_deg + delta_deg)
                st = replace(st, camera_yaw_deg=new_yaw, camera_offset_from_north_deg=new_off)
                phase = MotionPhase.TURNING if abs(delta_deg) > 1e-4 else phase
            elif event.kind is MotionEventKind.JUMP_START:
                phase = MotionPhase.JUMPING
            elif event.kind is MotionEventKind.LANDED:
                if event.landing is not None:
                    cell = self.grid.get(event.landing)
                    elev = cell.elevation_m if (cell is not None and cell.elevation_m is not None) else st.elevation_m
                    st = self.model.advance_jump_to(st, event.landing, elev)
                phase = MotionPhase.LANDING
            elif event.kind is MotionEventKind.CONTACT:
                st = replace(st, speed_mps=0.0, active_keys=KeyMask.NONE)
                phase = MotionPhase.BLOCKED
            elif event.kind is MotionEventKind.SETTLED:
                st = replace(st, speed_mps=0.0, active_keys=KeyMask.NONE)
                phase = MotionPhase.IDLE
            elif event.kind is MotionEventKind.FIX and event.fix is not None:
                fix: PositionFix = event.fix
                ly = fix.layer if fix.layer is not None else st.layer
                cid = self.grid.metadata.spec.clamp_cell(fix.point.col, fix.point.row, ly)
                cell = self.grid.get(cid)
                elev = fix.elevation_m
                if elev is None:
                    elev = cell.elevation_m if (cell is not None and cell.elevation_m is not None) else st.elevation_m
                st = replace(
                    st,
                    col=float(fix.point.col),
                    row=float(fix.point.row),
                    layer=int(ly),
                    elevation_m=float(elev),
                    body_yaw_deg=float(fix.body_yaw_deg) if fix.body_yaw_deg is not None else st.body_yaw_deg,
                    speed_mps=0.0,
                    estimated_drift_cells=max(0.0, float(fix.error_cells)),
                )
                pos_valid = True
                if fix.body_yaw_deg is not None:
                    body_known = True
                phase = MotionPhase.IDLE
            elif event.kind is MotionEventKind.CAMERA_REFERENCE:
                if event.camera_yaw_deg is None or not math.isfinite(event.camera_yaw_deg):
                    raise ValueError("Camera reference requires a measured heading")
                if st.active_keys != KeyMask.NONE:
                    raise ValueError("Camera reference requires stationary input")
                st = replace(st, camera_yaw_deg=wrap_360(event.camera_yaw_deg),
                             camera_offset_from_north_deg=wrap_180(event.camera_yaw_deg))
                north_trusted = True
                phase = MotionPhase.IDLE
            elif event.kind is MotionEventKind.NORTH_RESET:
                st = replace(st, camera_yaw_deg=0.0, camera_offset_from_north_deg=0.0, speed_mps=0.0, active_keys=KeyMask.NONE)
                north_trusted = True
                phase = MotionPhase.IDLE
            elif event.kind is MotionEventKind.PITCH_LOCKED:
                pitch_locked = True

            nxt = TwinFrame(
                seq=max(cur.seq + 1, int(event.seq)),
                mono_ms=mono_ms,
                state=st,
                phase=phase,
                position_valid=pos_valid,
                north_trusted=north_trusted,
                pitch_locked=pitch_locked,
                body_known=body_known,
                overlay_version=cur.overlay_version,
            )
            self._current = nxt
            listeners = tuple(self._listeners)

        from maapetit.agent.task_control import TaskStopped

        for cb in listeners:
            try:
                cb(nxt)
            except TaskStopped:
                raise
            except Exception:
                pass
        return nxt

    def _clamp_and_update_elevation(self, state: TwinState) -> TwinState:
        spec = self.grid.metadata.spec
        c = max(0.0, min(float(spec.width - 1), state.col))
        r = max(0.0, min(float(spec.height - 1), state.row))
        cid = spec.clamp_cell(c, r, state.layer)
        cell = self.grid.get(cid) or self.grid.find_cell_at(cid.col, cid.row, state.layer)
        if cell is not None and cell.elevation_m is not None:
            return replace(state, col=c, row=r, layer=cell.id.layer, elevation_m=cell.elevation_m)
        return replace(state, col=c, row=r)


__all__ = [
    "DriftBounds",
    "MotionModel",
    "MotionProfile",
    "NavigationDigitalTwin",
]
