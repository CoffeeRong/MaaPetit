"""L3 Navigation V2 事件驱动数字孪生（``NavigationDigitalTwin``）。

严格遵循 ``agent/next/`` 分层约束：本模块属于 L3，只导入纯契约（侧服务）与标准库，不接触 ``Runtime``。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import math
import threading

from maapetit.agent.navigation.motion_model import DriftBounds, GroundTiming, MotionModel, MotionProfile
from maapetit.agent.navigation.v2_contracts import (
    KeyMask,
    MotionEvent,
    MotionEventKind,
    MotionPhase,
    NavGridSnapshot,
    PositionFix,
    TwinFrame,
    TwinState,
    wrap_180,
    wrap_360,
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
        """Estimate along-track gain between trusted fixes on unobstructed walks."""
        if start.layer is None or start.layer != end.layer or min(start.score, end.score) < .8:
            return
        dx, dy = predicted.state.col - start.point.col, predicted.state.row - start.point.row
        length = math.hypot(dx, dy)
        if length < 6:
            return
        x, y = end.point.col - start.point.col, end.point.row - start.point.row
        gain = (x * dx + y * dy) / (length * length)
        if abs(x * dy - y * dx) > length * max(.65, .07 * length) or not .88 <= gain <= 1.14:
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
