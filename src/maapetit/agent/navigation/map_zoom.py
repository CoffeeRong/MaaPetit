"""定位和扫图共用的 M 地图缩放滑块读数、按钮位置与 ROI 换算。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.game_view import REFERENCE_SIZE, click_hud, scales_of
from maapetit.agent.img_types import Frame, I16Array, MaskBool

Uv = tuple[float, float]
UvRect = tuple[float, float, float, float]  # (left, top, right, bottom) in [0, 1]


# The left rail is pinned to the screen edge horizontally and centred vertically.
MAP_ZOOM_OUT_PT = (47, 439)
MAP_ZOOM_IN_PT = (46, 225)


def _slider_y(y: float, vs: float) -> float:
    return .5 + (y - .5) * vs


def click_zoom(runtime: Any, point: tuple[int, int], *, post_delay: float) -> bool:
    """click_hud handles the left anchor. Only the vertical offset remains."""
    _, vs = scales_of(runtime)
    x, y = point
    height = REFERENCE_SIZE[1]
    return click_hud(runtime, x, round(_slider_y(y / height, vs) * height), post_delay=post_delay)


def _slider_center(frame: Frame, cx: int, radius: int, vs: float) -> int:
    """Correct small horizontal shifts only when the + and - glyphs agree."""
    height = frame.shape[0] * vs / REFERENCE_SIZE[1]
    centers = []
    for (_, y), min_h, max_h in ((MAP_ZOOM_IN_PT, 14, 27), (MAP_ZOOM_OUT_PT, 4, 10)):
        cy = _slider_y(y / REFERENCE_SIZE[1], vs) * frame.shape[0]
        roi = frame[round(cy - 14 * height):round(cy + 14 * height), cx - radius:cx + radius, :3]
        mask = cv2.inRange(roi, np.array([190, 215, 215]), np.array([255, 255, 255]))
        # Snow and sand can leave isolated bright pixels beside a button.
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        if count < 2:
            return cx
        glyph = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, top, w, h = map(int, stats[glyph, :4])
        if not (.5 * radius <= w <= 1.15 * radius and min_h * height <= h <= max_h * height):
            return cx
        if abs(top + h / 2 - roi.shape[0] / 2) > 4 * height:
            return cx
        centers.append(x + (w - 1) / 2 - radius)
    if abs(centers[0] - centers[1]) > .10 * radius:
        return cx
    offset = round(sum(centers) / 2)
    return cx + offset if 1 < abs(offset) <= .45 * radius else cx


def _cap_rows(
    core: Frame, center: I16Array, foot: int, span: int, require_track: bool,
) -> tuple[MaskBool, bool]:
    """Follow the gold fill upwards from the foot, bridging only the dimple of the knob."""
    hsv = cv2.cvtColor(core, cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv, np.array([14, 90, 145 if require_track else 75]), np.array([34, 255, 255]))
    filled = (gold != 0).mean(axis=1) >= .70
    base = slice(foot - 2 * span, foot + 2 * span)
    baseline = np.median(center[base], axis=0)
    connected = filled & (np.abs(center - baseline).max(axis=1) <= 38)
    if connected[base].mean() < .5:
        # A passive locator can see an isolated, dim thumb with no visible
        # rail. It must never give a scan permission to move the camera.
        return filled, False
    kernel = np.ones((2 * span + 1, 1), np.uint8)
    joined = cv2.morphologyEx(connected.astype(np.uint8), cv2.MORPH_CLOSE, kernel).ravel()
    gaps = np.flatnonzero(joined[:foot + 1] == 0)
    if gaps.size:
        connected[:gaps[-1] + 1] = False
    return connected, True


def _slider_tip(
    roi: Frame, foot: int, span: int, top_stop: float, *, require_track: bool,
) -> int | None:
    radius = roi.shape[1] // 2
    half = max(2, round(radius * .31))
    band = slice(radius - half, radius + half)
    core = roi[:, band]
    center = np.median(core, axis=1).astype(np.int16)
    runs, anchored = _cap_rows(core, center, foot, span, require_track)
    if not anchored and require_track:
        return None

    # A flat stretch of yellow sand may touch the tip, but extends beyond both edges.
    delta = np.abs(roi.astype(np.int16) - center[:, None, :]).max(axis=2)
    if anchored:
        # A partial edge row can shift the upper stop by a full pixel on ultrawide frames.
        runs &= (delta[:, band] <= 16).mean(axis=1) > .8
    else:
        # Without a rail the locator needs a flat cap across at least a third
        # of the ROI. Narrow gold marks in the scenery can fill the core alone.
        cap_half = round(radius / 3)
        runs &= (delta[:, radius - cap_half:radius + cap_half] <= 16).all(axis=1)
    runs &= (delta[:, :radius - half] > 16).any(axis=1) & (delta[:, radius + half:] > 16).any(axis=1)
    # On a resized thumb a highlight may split the flat tip into two
    # short bands. Count both sides only when the track is anchored.
    windows = np.lib.stride_tricks.sliding_window_view(runs, span)
    sustained = windows[:, 0] & windows[:, 1] & (windows.mean(axis=1) >= .75)
    if anchored:
        flank = max(2, (span + 1) // 2)
        cap_rows = np.lib.stride_tricks.sliding_window_view(runs, 2 * flank + 2)
        sustained[:len(cap_rows)] |= cap_rows[:, :flank].all(axis=1) & cap_rows[:, -flank:].all(axis=1)
    tops = np.flatnonzero(sustained)
    if not tops.size:
        return None
    tip = int(tops[0])
    if not anchored:
        return tip if tops[-1] - tip <= 3 * span else None

    # Reject a bare rail. The knob has shoulders on both sides below its rounded tip.
    shoulder = round(radius * .59)
    wide = delta[:, [radius - shoulder, radius + shoulder]].max(axis=1) <= 32
    if tip < top_stop - 1.3 * span:
        # A narrow gold path can connect from outside the physical range.
        cap = np.lib.stride_tricks.sliding_window_view(wide, span).all(axis=1)
        candidates = tops[(np.abs(tops - top_stop) <= span) & cap[tops]]
        if not candidates.size:
            return None
        tip = int(candidates[0])
    return tip if wide[tip + span:tip + 4 * span].sum() >= span else None


def _try_pixel_rect(width: int, height: int, roi: UvRect) -> tuple[int, int, int, int] | None:
    """将归一化 `[left, top, right, bottom]` ROI 转换为合法整型像素矩形 `(x, y, w, h)`。"""
    if width <= 0 or height <= 0:
        return None
    left_n, top_n, right_n, bottom_n = roi
    if not all(math.isfinite(v) for v in (left_n, top_n, right_n, bottom_n)):
        return None
    if left_n >= right_n or top_n >= bottom_n:
        return None
    x0 = int(math.floor(max(0.0, min(1.0, left_n)) * width))
    y0 = int(math.floor(max(0.0, min(1.0, top_n)) * height))
    x1 = int(math.ceil(max(0.0, min(1.0, right_n)) * width))
    y1 = int(math.ceil(max(0.0, min(1.0, bottom_n)) * height))
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


class MapZoomEndpoint(StrEnum):
    """M 地图左侧缩放滑块端点分类。"""

    UNKNOWN = "unknown"
    MIN = "min"
    MID = "mid"
    MAX = "max"


@dataclass(frozen=True, slots=True)
class MapZoomReading:
    """单帧 M 地图缩放滑块读数。"""

    fraction: float | None
    endpoint: MapZoomEndpoint
    bottom_bar_detected: bool

    @property
    def at_maximum(self) -> bool:
        return self.endpoint == MapZoomEndpoint.MAX


class MapZoomReader:
    """从 M 地图左侧滑块 ROI 读取黄色滑块平顶边并映射到 `[0, 1]`（0=Min, 1=Max）。"""

    SLIDER_ROI: UvRect = (
        (MAP_ZOOM_IN_PT[0] - 23) / REFERENCE_SIZE[0], .335,
        (MAP_ZOOM_IN_PT[0] + 23) / REFERENCE_SIZE[0], .568,
    )
    MAP_BOTTOM_BAR_ROI: UvRect = (0.060, 0.706, 0.346, 0.769)
    MAP_CENTER_SCROLL_POINT: Uv = (0.500, 0.500)
    LOAD_GRID_TOGGLE_POINT: Uv = (0.892, 0.056)

    MIN_ZOOM_MAX_FRACTION: float = 0.05
    MAX_ZOOM_MIN_FRACTION: float = 0.95
    TRACK_TOP_NORM_Y: float = 0.3514
    TRACK_BOTTOM_NORM_Y: float = 0.5202
    BOTTOM_BAR_TEMPLATE_THRESHOLD: float = 0.75

    def __init__(self, bottom_bar_template: Frame | None = None) -> None:
        self._bottom_bar_template = bottom_bar_template

    @staticmethod
    def _scale_left_hud_roi(
        roi: UvRect,
        *,
        horizontal_scale: float = 1.0,
        vertical_scale: float = 1.0,
        bottom_anchored: bool = False,
    ) -> UvRect:
        """按 21:9 边缘贴边横向压缩与 16:10 纵向 MatchWidth 缩放映射归一化左侧 HUD ROI。"""
        hs = min(1.0, max(0.4, float(horizontal_scale)))
        vs = min(1.0, max(0.4, float(vertical_scale)))
        left_n, top_n, right_n, bottom_n = roi
        if hs < 0.999:
            left_n = max(0.0, left_n * hs)
            right_n = min(1.0, right_n * hs)
        if vs < 0.999:
            if bottom_anchored:
                top_n = max(0.0, 1.0 - (1.0 - top_n) * vs)
                bottom_n = min(1.0, 1.0 - (1.0 - bottom_n) * vs)
            else:
                top_n = max(0.0, _slider_y(top_n, vs))
                bottom_n = min(1.0, _slider_y(bottom_n, vs))
        return (left_n, top_n, right_n, bottom_n)

    @classmethod
    def estimate_zoom_fraction(
        cls,
        frame_bgr: Frame | None,
        *,
        horizontal_scale: float = 1.0,
        vertical_scale: float = 1.0,
        require_track: bool = False,
    ) -> float | None:
        """Read a slider in the normalized frame. Camera scans require a connected track."""
        if (frame_bgr is None or frame_bgr.ndim != 3 or frame_bgr.shape[2] < 3
                or frame_bgr.dtype != np.uint8):
            return None
        h, w = frame_bgr.shape[:2]
        if h < 180 or w < 320:
            return None
        hs = min(1., max(.4, horizontal_scale))
        vs = min(1., max(.4, vertical_scale))
        left, top, right, bottom = cls._scale_left_hud_roi(
            cls.SLIDER_ROI, horizontal_scale=hs, vertical_scale=vs,
        )
        cx = round((left + right) * w / 2)
        radius = max(6, round((right - left) * w / 2))
        if cx < radius or cx + radius > w:
            return None
        cx = _slider_center(frame_bgr, cx, radius, vs)
        if cx < radius or cx + radius > w:
            return None
        y0 = round(top * h)
        roi = frame_bgr[y0:round(bottom * h), cx - radius:cx + radius, :3]
        span = max(2, round(.008 * h * vs))
        foot = round(_slider_y(.545, vs) * h) - y0
        top_stop = _slider_y(cls.TRACK_TOP_NORM_Y, vs) * h - y0
        tip = _slider_tip(roi, foot, span, top_stop, require_track=require_track)
        if tip is None:
            return None
        # Undo MatchWidth around the same centre used for the buttons and the rail.
        ny = .5 + ((y0 + tip) / h - .5) / vs
        if not .341 <= ny <= .532:
            return None
        fraction = (cls.TRACK_BOTTOM_NORM_Y - ny) / (cls.TRACK_BOTTOM_NORM_Y - cls.TRACK_TOP_NORM_Y)
        return min(1., max(0., fraction))

    @classmethod
    def classify(cls, fraction: float | None) -> MapZoomEndpoint:
        if fraction is None or not math.isfinite(fraction):
            return MapZoomEndpoint.UNKNOWN
        if fraction <= cls.MIN_ZOOM_MAX_FRACTION:
            return MapZoomEndpoint.MIN
        if fraction >= cls.MAX_ZOOM_MIN_FRACTION:
            return MapZoomEndpoint.MAX
        return MapZoomEndpoint.MID

    @classmethod
    def is_two_frame_min_confirmed(cls, f1: float | None, f2: float | None) -> bool:
        return (
            f1 is not None
            and f2 is not None
            and math.isfinite(f1)
            and math.isfinite(f2)
            and f1 <= cls.MIN_ZOOM_MAX_FRACTION
            and f2 <= cls.MIN_ZOOM_MAX_FRACTION
        )

    @classmethod
    def is_two_frame_max_confirmed(cls, f1: float | None, f2: float | None) -> bool:
        return (
            f1 is not None
            and f2 is not None
            and math.isfinite(f1)
            and math.isfinite(f2)
            and f1 >= cls.MAX_ZOOM_MIN_FRACTION
            and f2 >= cls.MAX_ZOOM_MIN_FRACTION
        )

    def _detect_bottom_bar(
        self,
        frame_bgr: Frame | None,
        has_slider: bool,
        *,
        horizontal_scale: float = 1.0,
        vertical_scale: float = 1.0,
    ) -> bool:
        if frame_bgr is None or getattr(frame_bgr, "ndim", 0) != 3 or frame_bgr.size == 0:
            return False
        fh, fw = int(frame_bgr.shape[0]), int(frame_bgr.shape[1])
        scaled_roi = self._scale_left_hud_roi(
            self.MAP_BOTTOM_BAR_ROI,
            horizontal_scale=horizontal_scale,
            vertical_scale=vertical_scale,
            bottom_anchored=True,
        )
        rect = _try_pixel_rect(fw, fh, scaled_roi)
        if rect is None:
            return False
        rx, ry, rw, rh = rect
        sub = frame_bgr[ry : ry + rh, rx : rx + rw]
        if self._bottom_bar_template is not None and self._bottom_bar_template.size > 0:
            tpl = cv2.resize(self._bottom_bar_template, (rw, rh), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(sub, tpl, cv2.TM_CCOEFF_NORMED)[0, 0])
            return math.isfinite(score) and score >= self.BOTTOM_BAR_TEMPLATE_THRESHOLD
        if not has_slider:
            return False
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        light = cv2.inRange(hsv, np.array([0, 0, 140], dtype=np.uint8), np.array([180, 95, 255], dtype=np.uint8))
        return float(np.count_nonzero(light)) / float(max(1, rw * rh)) >= 0.035

    def read(
        self,
        frame_bgr: Frame | None,
        *,
        horizontal_scale: float = 1.0,
        vertical_scale: float = 1.0,
        require_track: bool = False,
    ) -> MapZoomReading:
        fraction = self.estimate_zoom_fraction(
            frame_bgr,
            horizontal_scale=horizontal_scale,
            vertical_scale=vertical_scale,
            require_track=require_track,
        )
        bottom_bar = self._detect_bottom_bar(
            frame_bgr,
            fraction is not None,
            horizontal_scale=horizontal_scale,
            vertical_scale=vertical_scale,
        )
        return MapZoomReading(
            fraction=fraction,
            endpoint=self.classify(fraction),
            bottom_bar_detected=bottom_bar,
        )


__all__ = [
    "MAP_ZOOM_IN_PT",
    "MAP_ZOOM_OUT_PT",
    "click_zoom",
    "MapZoomEndpoint",
    "MapZoomReader",
    "MapZoomReading",
    "Uv",
    "UvRect",
    "_try_pixel_rect",
]
