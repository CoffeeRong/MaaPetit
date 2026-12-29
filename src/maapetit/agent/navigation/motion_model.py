"""Pure navigation kinematics shared by offline planning and live motion feedback."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import math

from .v2_contracts import CellId, KeyMask, TwinState, angle_unit, wrap_180, wrap_360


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
        if pulse and not keys.gait_only:
            # The turn pulse consumes the same startup budget on short and long legs.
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
