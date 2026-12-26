"""L2 Navigation V2 感知与探测原语（16:9 视口基准）。

包含：
- ``GroundFlowEstimator``：地面多块相位相关光流估计（前向/侧向归一化速度与有效纹理块计数）；
- ``CollisionClassifier``：带启动宽限期的 5 态碰撞分类器（Free/WallStop/Slide/Stuck/Unknown），
  遵守硬不变量 ``camera_yaw_delta_deg == 0.0``；
- ``MapPanOdometry``：M 图平移累积里程计，输出粗估位置与带中心重叠缓冲的象限剪枝边界；
- ``StepPromptObserver``：16:9 空格跳跃提示观测器（输出布尔与连续分数）；
- ``RescueDialogReader``：ESC 手机「脱离卡死」弹窗状态识别（Nearby / Entrance / Cooling / Unknown）。

严格遵守 ``agent/next/`` 层约束：本模块属于 L2，不接触 ``Runtime``，不调用 ``cv2.imread`` / ``np.load``。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from maapetit.agent.jump_vision import has_jump_prompt
from maapetit.agent.next.l1.patrol_controls import PatrolControls
from maapetit.agent.tree_chopping.vision import PLAYER_TILE_CENTER_XY, detect_adjacent_tree_trunk_xy
from maapetit.agent.navigation.tree_detection import scene_tree_detector
from maapetit.agent.navigation.v2_contracts import (
    CollisionAssessment,
    CollisionState,
    GridPoint,
    GridSpec,
    GroundFlowObservation,
    KeyMask,
    RescueText,
)


@dataclass(frozen=True, slots=True)
class MapPanStep:
    keys: KeyMask
    hold_ms: int
    is_max_zoom: bool


@dataclass(frozen=True, slots=True)
class MapSearchBounds:
    min_col: float
    max_col: float
    min_row: float
    max_row: float
    quadrant_tag: str = ""


class MapPanOdometry:
    """累计 M 图平移时长并估算玩家象限，用于 max 缩放精配准时剪枝对称假匹配（对齐 BPP MapPanOdometry）。"""

    MIN_ZOOM_CELLS_PER_MS_X: float = 0.48
    MIN_ZOOM_CELLS_PER_MS_Y: float = 0.40
    MAX_ZOOM_CELLS_PER_MS_X: float = 0.28
    MAX_ZOOM_CELLS_PER_MS_Y: float = 0.26
    MIN_ZOOM_VIEWPORT_CELLS_X: float = 148.0
    MIN_ZOOM_VIEWPORT_CELLS_Y: float = 92.0
    MAX_ZOOM_VIEWPORT_CELLS_X: float = 79.0
    MAX_ZOOM_VIEWPORT_CELLS_Y: float = 49.5

    def __init__(self, spec: GridSpec) -> None:
        self.spec = spec
        self._steps: list[MapPanStep] = []
        self._cam_col: float = spec.width * 0.5
        self._cam_row: float = spec.height * 0.5
        self.net_hold_x_ms: int = 0
        self.net_hold_y_ms: int = 0

    @property
    def steps(self) -> tuple[MapPanStep, ...]:
        return tuple(self._steps)

    @property
    def estimated_camera_center(self) -> GridPoint:
        return GridPoint(self._cam_col, self._cam_row)

    def record_pan(self, keys: KeyMask, hold_ms: int, *, is_max_zoom: bool) -> None:
        ms = int(hold_ms)
        if ms <= 0 or keys == KeyMask.NONE:
            return
        sx = (1 if (keys & KeyMask.D) else 0) - (1 if (keys & KeyMask.A) else 0)
        sy = (1 if (keys & KeyMask.S) else 0) - (1 if (keys & KeyMask.W) else 0)
        if sx == 0 and sy == 0:
            return
        self._steps.append(MapPanStep(keys, ms, bool(is_max_zoom)))
        self.net_hold_x_ms += sx * ms
        self.net_hold_y_ms += sy * ms

        diag_scale = 0.78 if (sx != 0 and sy != 0) else 1.0
        rate_x = self.MAX_ZOOM_CELLS_PER_MS_X if is_max_zoom else self.MIN_ZOOM_CELLS_PER_MS_X
        rate_y = self.MAX_ZOOM_CELLS_PER_MS_Y if is_max_zoom else self.MIN_ZOOM_CELLS_PER_MS_Y

        margin_x = min(self.spec.width * 0.12, 18.0)
        margin_y = min(self.spec.height * 0.12, 18.0)
        self._cam_col = max(margin_x, min(max(margin_x, self.spec.width - margin_x), self._cam_col + sx * ms * rate_x * diag_scale))
        self._cam_row = max(margin_y, min(max(margin_y, self.spec.height - margin_y), self._cam_row + sy * ms * rate_y * diag_scale))

    def estimate_player_cell(
        self, anchor_u: float, anchor_v: float, *, is_max_zoom: bool, target_u: float = 0.50, target_v: float = 0.43,
    ) -> GridPoint:
        vw = self.MAX_ZOOM_VIEWPORT_CELLS_X if is_max_zoom else self.MIN_ZOOM_VIEWPORT_CELLS_X
        vh = self.MAX_ZOOM_VIEWPORT_CELLS_Y if is_max_zoom else self.MIN_ZOOM_VIEWPORT_CELLS_Y
        col = max(0.0, min(max(0.0, self.spec.width - 1.0), self._cam_col + (float(anchor_u) - target_u) * vw))
        row = max(0.0, min(max(0.0, self.spec.height - 1.0), self._cam_row + (float(anchor_v) - target_v) * vh))
        return GridPoint(col, row)

    def build_search_bounds(
        self, anchor_u: float, anchor_v: float, *, is_max_zoom: bool, target_u: float = 0.50, target_v: float = 0.43,
    ) -> MapSearchBounds:
        center_col = self.spec.width * 0.5
        center_row = self.spec.height * 0.5
        est = self.estimate_player_cell(anchor_u, anchor_v, is_max_zoom=is_max_zoom, target_u=target_u, target_v=target_v)
        dx = est.col - center_col
        dy = est.row - center_row

        commit_x = max(8.0, min(15.0, self.spec.width * 0.07))
        commit_y = max(8.0, min(15.0, self.spec.height * 0.07))
        buf_x = max(10.0, min(24.0, self.spec.width * 0.12))
        buf_y = max(10.0, min(24.0, self.spec.height * 0.12))

        min_c, max_c = 0.0, float(self.spec.width)
        min_r, max_r = 0.0, float(self.spec.height)
        tags: list[str] = []
        if dx <= -commit_x:
            max_c = min(float(self.spec.width), center_col + buf_x)
            tags.append("W")
        elif dx >= commit_x:
            min_c = max(0.0, center_col - buf_x)
            tags.append("E")
        if dy <= -commit_y:
            max_r = min(float(self.spec.height), center_row + buf_y)
            tags.append("N")
        elif dy >= commit_y:
            min_r = max(0.0, center_row - buf_y)
            tags.append("S")
        return MapSearchBounds(min_c, max_c, min_r, max_r, "".join(tags))


class GroundFlowEstimator:
    """16:9 画面地面多块相位相关光流估计器（区分前向推进与贴墙侧滑）。"""

    # 16:9 下避开人物中心与四角 HUD，采左右两侧地面纹理块（归一化 UV）
    _BLOCKS_UV: tuple[tuple[float, float, float, float], ...] = (
        (0.14, 0.24, 0.34, 0.46),
        (0.66, 0.24, 0.86, 0.46),
        (0.14, 0.54, 0.34, 0.74),
        (0.66, 0.54, 0.86, 0.74),
    )

    def __init__(self, *, min_texture_std: float = 6.0, min_response: float = 0.12) -> None:
        self.min_texture_std = float(min_texture_std)
        self.min_response = float(min_response)
        self._prev_gray: Frame | None = None

    def reset(self, frame: Frame | None = None) -> None:
        self._prev_gray = self._to_gray(frame) if frame is not None else None

    def observe(
        self,
        frame: Frame | None,
        *,
        dt_seconds: float,
        move_keys: KeyMask,
    ) -> GroundFlowObservation:
        dt = max(1e-3, float(dt_seconds))
        gray = self._to_gray(frame)
        if gray is None:
            return GroundFlowObservation(False, 0.0, 0.0, dt, 0, reason="NoFrame")
        prev = self._prev_gray
        self._prev_gray = gray
        if prev is None or prev.shape != gray.shape:
            return GroundFlowObservation(False, 0.0, 0.0, dt, 0, reason="FirstFrame")

        h, w = gray.shape[:2]
        # 期望画面背景光流方向与角色屏幕移动方向相反：
        # 按 W（角色上移）→ 地面向下流 (+dy)；按 D（角色右移）→ 地面向左流 (-dx)。
        d = move_keys.direction_only
        cmd_x = (1.0 if (d & KeyMask.D) else 0.0) - (1.0 if (d & KeyMask.A) else 0.0)
        cmd_y = (1.0 if (d & KeyMask.S) else 0.0) - (1.0 if (d & KeyMask.W) else 0.0)
        cmd_norm = math.hypot(cmd_x, cmd_y)
        if cmd_norm < 1e-6:
            return GroundFlowObservation(False, 0.0, 0.0, dt, 0, is_suppressed=True, reason="NoMoveDir")
        # 期望地面流动单位向量 = (-cmd_x, -cmd_y) / norm
        exp_fx, exp_fy = -cmd_x / cmd_norm, -cmd_y / cmd_norm
        # 侧向单位向量（顺时针 90°）
        lat_fx, lat_fy = -exp_fy, exp_fx

        fwd_vals: list[float] = []
        lat_vals: list[float] = []
        hanning_cache: dict[tuple[int, int], Frame] = {}
        for u0, v0, u1, v1 in self._BLOCKS_UV:
            x0, y0 = int(round(u0 * w)), int(round(v0 * h))
            x1, y1 = int(round(u1 * w)), int(round(v1 * h))
            bw, bh = x1 - x0, y1 - y0
            if bw < 24 or bh < 24:
                continue
            p_roi = prev[y0:y1, x0:x1]
            c_roi = gray[y0:y1, x0:x1]
            if float(np.std(p_roi)) < self.min_texture_std or float(np.std(c_roi)) < self.min_texture_std:
                continue
            win = hanning_cache.get((bw, bh))
            if win is None:
                win = cv2.createHanningWindow((bw, bh), cv2.CV_32F)
                hanning_cache[(bw, bh)] = win
            (dx, dy), resp = cv2.phaseCorrelate(p_roi, c_roi, win)
            if not (math.isfinite(dx) and math.isfinite(dy) and resp >= self.min_response):
                continue
            nx = float(dx) / float(w) / dt
            ny = float(dy) / float(h) / dt
            fwd_vals.append(nx * exp_fx + ny * exp_fy)
            lat_vals.append(nx * lat_fx + ny * lat_fy)

        if len(fwd_vals) < 2:
            return GroundFlowObservation(False, 0.0, 0.0, dt, len(fwd_vals), reason="WeakTexture")

        return GroundFlowObservation(
            is_known=True,
            forward_norm_per_sec=float(np.median(fwd_vals)),
            lateral_norm_per_sec=float(np.median(lat_vals)),
            dt_seconds=dt,
            valid_blocks=len(fwd_vals),
            reason="Ok",
        )

    @staticmethod
    def _to_gray(frame: Frame | None) -> Frame | None:
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        if frame.ndim == 3:
            g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        else:
            g = frame
        # 降采样至 320x180（16:9）保持每帧光流 < 1.5ms
        if g.shape[1] > 320:
            g = cv2.resize(g, (320, 180), interpolation=cv2.INTER_AREA)
        return g.astype(np.float32)


@dataclass(frozen=True)
class CollisionClassifierOptions:
    startup_grace_seconds: float = 0.40
    low_forward_ratio_threshold: float = 0.20
    min_cruise_forward_norm_per_sec: float = 0.015
    min_slide_lateral_norm_per_sec: float = 0.012
    max_free_lateral_norm_per_sec: float = 0.010
    min_low_flow_samples: int = 4
    min_slide_samples: int = 3
    stuck_sample_threshold: int = 8
    max_cumulative_slide_norm: float = 0.09
    max_unknown_consecutive: int = 6


class CollisionClassifier:
    """地面光流 5 态碰撞分类器（对齐 BPP CollisionClassifier）。"""

    def __init__(self, options: CollisionClassifierOptions | None = None) -> None:
        self.options = options or CollisionClassifierOptions()
        self._recent_lateral: deque[float] = deque(maxlen=max(self.options.min_slide_samples, 6))
        self._cruise_peak_forward: float = 0.0
        self._consecutive_low_flow: int = 0
        self._consecutive_slide: int = 0
        self._consecutive_unknown: int = 0
        self._last_lateral_sign: int = 0
        self._cumulative_lateral_norm: float = 0.0

    def reset(self) -> None:
        self._recent_lateral.clear()
        self._cruise_peak_forward = 0.0
        self._consecutive_low_flow = 0
        self._consecutive_slide = 0
        self._consecutive_unknown = 0
        self._last_lateral_sign = 0
        self._cumulative_lateral_norm = 0.0

    def observe(
        self,
        sample: GroundFlowObservation,
        *,
        elapsed_moving_seconds: float,
        suppressed: bool = False,
    ) -> CollisionAssessment:
        opt = self.options
        if suppressed or sample.is_suppressed:
            return CollisionAssessment(
                CollisionState.UNKNOWN, 1.0, 0.0, self._cumulative_lateral_norm,
                sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, self._consecutive_unknown,
                "Suppressed",
            )
        if elapsed_moving_seconds < opt.startup_grace_seconds:
            if sample.is_known and sample.forward_norm_per_sec > self._cruise_peak_forward:
                self._cruise_peak_forward = sample.forward_norm_per_sec
            return CollisionAssessment(
                CollisionState.UNKNOWN, 1.0, 0.0, self._cumulative_lateral_norm,
                sample.valid_blocks, 0, 0, 0, "StartupGrace",
            )
        if not sample.is_known:
            self._consecutive_unknown += 1
            return CollisionAssessment(
                CollisionState.UNKNOWN, 0.0, 0.0, self._cumulative_lateral_norm,
                sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, self._consecutive_unknown,
                f"Unknown:{sample.reason}",
            )

        self._consecutive_unknown = 0
        fwd = max(0.0, float(sample.forward_norm_per_sec))
        lat = float(sample.lateral_norm_per_sec)
        if fwd > self._cruise_peak_forward:
            self._cruise_peak_forward = fwd

        ref_cruise = max(self._cruise_peak_forward, opt.min_cruise_forward_norm_per_sec)
        ratio = fwd / ref_cruise
        is_low_fwd = ratio < opt.low_forward_ratio_threshold or fwd < opt.min_cruise_forward_norm_per_sec * 0.25
        lat_sign = (1 if lat > 0 else -1) if abs(lat) >= opt.min_slide_lateral_norm_per_sec else 0

        if not is_low_fwd and abs(lat) <= opt.max_free_lateral_norm_per_sec:
            self._consecutive_low_flow = 0
            self._consecutive_slide = 0
            self._last_lateral_sign = 0
            self._cumulative_lateral_norm = 0.0
            self._recent_lateral.clear()
            return CollisionAssessment(
                CollisionState.FREE, ratio, lat, self._cumulative_lateral_norm,
                sample.valid_blocks, 0, 0, 0, f"Free:ratio={ratio:.2f}",
            )

        if is_low_fwd and lat_sign != 0:
            if self._last_lateral_sign in (0, lat_sign):
                self._consecutive_slide += 1
                self._last_lateral_sign = lat_sign
                self._recent_lateral.append(lat)
                self._cumulative_lateral_norm += lat * sample.dt_seconds
            else:
                self._consecutive_slide = 1
                self._last_lateral_sign = lat_sign
                self._cumulative_lateral_norm = lat * sample.dt_seconds
                self._recent_lateral.clear()
                self._recent_lateral.append(lat)
            self._consecutive_low_flow += 1
            mean_lat = sum(self._recent_lateral) / max(1, len(self._recent_lateral))
            if (
                self._consecutive_slide >= opt.min_slide_samples
                or abs(self._cumulative_lateral_norm) >= opt.max_cumulative_slide_norm
            ):
                return CollisionAssessment(
                    CollisionState.SLIDE, ratio, mean_lat, self._cumulative_lateral_norm,
                    sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, 0,
                    f"Slide:lat={mean_lat:.3f},cum={self._cumulative_lateral_norm:.3f}",
                )
        elif is_low_fwd:
            self._consecutive_low_flow += 1
            if self._consecutive_low_flow >= opt.stuck_sample_threshold:
                return CollisionAssessment(
                    CollisionState.STUCK, ratio, lat, self._cumulative_lateral_norm,
                    sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, 0,
                    f"Stuck:low={self._consecutive_low_flow}",
                )
            if self._consecutive_low_flow >= opt.min_low_flow_samples:
                return CollisionAssessment(
                    CollisionState.WALL_STOP, ratio, lat, self._cumulative_lateral_norm,
                    sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, 0,
                    f"WallStop:ratio={ratio:.2f},n={self._consecutive_low_flow}",
                )

        return CollisionAssessment(
            CollisionState.FREE, ratio, lat, self._cumulative_lateral_norm,
            sample.valid_blocks, self._consecutive_low_flow, self._consecutive_slide, 0,
            f"Transient:ratio={ratio:.2f}",
        )


def trunk_ahead(frame: Frame) -> tuple[float, float] | None:
    trunk = detect_adjacent_tree_trunk_xy(frame)
    if trunk is None:
        return None
    ox, oy = PLAYER_TILE_CENTER_XY
    x, y = trunk
    if not (24 <= oy - y <= 178 and abs(x - ox) <= max(22, (oy - y) * 0.48)):
        return None
    return x, y


class LoggingTools:
    def __init__(self, controls: PatrolControls) -> None:
        self._controls = controls

    def prepare(self, auto_eat: bool) -> None:
        self._controls.guard()
        scene_tree_detector()
        self._controls.ensure_stamina(auto_eat)
        self._controls.equip_axe()

    def _target(self) -> tuple[str, tuple[float, float]] | None:
        frame = self._controls.frame()
        trunk = trunk_ahead(frame)
        if not trunk or not self._controls.axe_ready(frame):
            return None
        kind = scene_tree_detector().confirm(frame, trunk)
        self._controls.guard()
        return (kind, trunk) if kind is not None else None

    def confirmed(self) -> bool:
        first = self._target()
        if not first:
            return False
        self._controls.wait(0.12)
        second = self._target()
        return bool(second and first[0] == second[0] and math.dist(first[1], second[1]) <= 22)

    def face(self) -> None:
        self._controls.pulse("forward", 0.06)
        self._controls.wait(0.18)

    def swing(self) -> None:
        self._controls.pulse("primary_action", 0.08)
        self._controls.wait(1.55)

    def collect(self) -> bool:
        if not self._controls.can_collect():
            return False
        self._controls.pulse("interact", 1.0)
        self._controls.wait(0.2)
        return True

    def release(self) -> None:
        self._controls.release()

    def guard(self) -> None:
        self._controls.guard()



class StepPromptObserver:
    """16:9 空格跳跃提示观测器（复用 ``jump_vision.has_jump_prompt``）。"""

    def detect_score(self, frame: Frame | None) -> tuple[bool, float]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return (False, 0.0)
        present = bool(has_jump_prompt(frame, horizontal_scale=1.0))
        return (present, 1.0 if present else 0.0)


class RescueDialogReader:
    """16:9 手机「脱离卡死」对话框文本分类器（纯文本匹配，可由 L1 OCR 驱动）。"""

    @staticmethod
    def classify_text(text: str) -> RescueText:
        norm = "".join(str(text or "").split())
        if not norm:
            return RescueText.UNKNOWN
        if any(k in norm for k in ("冷却", "稍后再试", "还需等待", "cooldown")):
            return RescueText.COOLING
        if any(k in norm for k in ("入口", "起点", "回到星门", "返回入口", "entrance")):
            return RescueText.ENTRANCE
        if any(k in norm for k in ("附近", "安全位置", "脱离卡死", "nearby")):
            return RescueText.NEARBY
        return RescueText.UNKNOWN


__all__ = [
    "CollisionClassifier",
    "CollisionClassifierOptions",
    "GroundFlowEstimator",
    "MapPanOdometry",
    "MapPanStep",
    "MapSearchBounds",
    "RescueDialogReader",
    "StepPromptObserver",
]
