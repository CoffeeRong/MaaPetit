"""Read the M-map zoom control and wait for a measured, settled endpoint."""
from __future__ import annotations

from collections.abc import Callable
import math
import time
from typing import Any, Literal

import cv2
import numpy as np

from maapetit.agent.frame_clock import captured_ms, snapshot
from maapetit.agent.game_view import click_hud, horizontal_scale_of, hud_x
from maapetit.agent.img_types import Frame, I16Array, MaskBool

MAP_ZOOM_OUT_PT = (47, 439)
MAP_ZOOM_IN_PT = (46, 225)
# Seven intervals between the end stops, plus one tap for a missed input.
ZOOM_CLICKS = 8
_ZOOM_ATTEMPTS = 3
_SETTLE_SAMPLES = 6
Endpoint = Literal["min", "max"]


def _filled_track(core: Frame, center: I16Array, foot: int, span: int) -> MaskBool:
    """Keep the gold run connected to the foot shared by every slider position."""
    gold = cv2.inRange(cv2.cvtColor(core, cv2.COLOR_BGR2HSV), np.array([14, 90, 145]), np.array([34, 255, 255]))
    base = slice(foot - 2 * span, foot + 2 * span)
    baseline = np.median(center[base], axis=0)
    filled = (gold != 0).mean(axis=1) >= .70
    filled &= np.abs(center - baseline).max(axis=1) <= 38
    if filled[base].mean() < .5:
        return np.zeros(len(core), dtype=bool)
    # Bridge the darker dimple in the knob, never a long empty track.
    kernel = np.ones((2 * span + 1, 1), np.uint8)
    joined = cv2.morphologyEx(filled.astype(np.uint8), cv2.MORPH_CLOSE, kernel).ravel()
    gaps = np.flatnonzero(joined[:foot + 1] == 0)
    if gaps.size:
        filled[:gaps[-1] + 1] = False
    return filled


def _slider_center(frame: Frame, cx: int, radius: int) -> int:
    """Correct small horizontal shifts only when the + and - glyphs agree."""
    height = frame.shape[0] / 720
    centers = []
    for (_, y), min_h, max_h in ((MAP_ZOOM_IN_PT, 14, 27), (MAP_ZOOM_OUT_PT, 4, 10)):
        roi = frame[round((y - 14) * height):round((y + 14) * height), cx - radius:cx + radius, :3]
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


def zoom_fraction(frame: Frame, horizontal_scale: float = 1.0) -> float | None:
    """Read the cap of the filled track, excluding disconnected scenery and +/- buttons.

    The track endpoints are the HUD heights measured by BetterPetitPlanet's
    MapZoomReader. The left-anchored control shrinks horizontally on wide displays.
    """
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or frame.dtype != np.uint8:
        return None
    h, w = frame.shape[:2]
    if h < 180 or w < 320:
        return None
    cx = round(hud_x(46, horizontal_scale) * w / 1280)
    radius = max(6, round(hud_x(23, horizontal_scale) * w / 1280))
    if cx < radius or cx + radius > w:
        return None
    cx = _slider_center(frame, cx, radius)
    if cx < radius or cx + radius > w:
        return None
    y0 = round(0.335 * h)
    roi = frame[y0:round(0.568 * h), cx - radius:cx + radius, :3]
    half = max(2, round(radius * 0.31))
    band = slice(radius - half, radius + half)
    core = roi[:, band]
    center = np.median(core, axis=1).astype(np.int16)
    span = max(2, round(.008 * h))
    runs = _filled_track(core, center, round(.545 * h) - y0, span)

    # Only accept a solid cap with edges on both sides. A flat stretch of
    # yellow sand can touch the cap, but extends sideways beyond the slider.
    delta = np.abs(roi.astype(np.int16) - center[:, None, :]).max(axis=2)
    runs &= (delta[:, band] <= 16).mean(axis=1) >= .8
    runs &= (delta[:, :radius - half] > 16).any(axis=1) & (delta[:, radius + half:] > 16).any(axis=1)
    windows = np.lib.stride_tricks.sliding_window_view(runs, span)
    sustained = windows[:, 0] & windows[:, 1] & (windows.mean(axis=1) >= .75)
    tops = np.flatnonzero(sustained)
    if not tops.size:
        return None
    tip = int(tops[0])
    # A naked track is narrower than the knob. Check its two shoulders
    # below the rounded tip, allowing for the darker dot at the centre.
    shoulder = round(radius * .59)
    wide = delta[:, [radius - shoulder, radius + shoulder]].max(axis=1) <= 32
    if y0 + tip < .341 * h:
        # A narrow gold path can connect to the slider from outside its
        # physical range. Require a contiguous cap at the actual top stop.
        cap = np.lib.stride_tricks.sliding_window_view(wide, span).all(axis=1)
        at_stop = np.abs(y0 + tops - .3514 * h) <= span
        candidates = tops[at_stop & cap[tops]]
        if not candidates.size:
            return None
        tip = int(candidates[0])
    if wide[tip + span:tip + 4 * span].sum() < span:
        return None
    top = (y0 + tip) / h
    if not .341 <= top <= .532:
        return None
    return min(1., max(0., (0.5202 - top) / (0.5202 - 0.3514)))


def at_zoom(fraction: float | None, target: Endpoint) -> bool:
    return fraction is not None and (fraction >= 0.95 if target == "max" else fraction <= 0.05)


def centered(point: tuple[float, float] | None, horizontal_scale: float, *, detail: bool = False) -> bool:
    """居中后再读昵称。放大后允许更宽的安全区，减少不必要的拖图。"""
    if point is None:
        return False
    x, y = point
    if detail:
        return abs(x - 640) <= 282 * horizontal_scale and 158 <= y <= 418
    return abs(x - 640) <= 124 * horizontal_scale and 230 <= y <= 396


def stable_pair(before: Frame, after: Frame) -> bool:
    earlier, later = captured_ms(before), captured_ms(after)
    if earlier is not None or later is not None:
        if earlier is None or later is None or earlier >= later:
            return False
    if before.shape != after.shape:
        return False
    h, w = before.shape[:2]
    roi = np.s_[h // 4:h * 3 // 4:3, w // 4:w * 3 // 4:3]
    return float(cv2.absdiff(before[roi], after[roi]).mean()) <= 2.5


def seek_zoom(
    runtime: Any, initial: Frame, target: Endpoint, visible: Callable[[Frame], bool], *,
    deadline: float = math.inf, clock: Callable[[], float] = time.monotonic, clicks: int = ZOOM_CLICKS,
) -> Frame | None:
    """Return the latest stable view when the caller only needs one frame."""
    pair = seek_zoom_pair(runtime, initial, target, visible, deadline=deadline, clock=clock, clicks=clicks)
    return pair[1] if pair is not None else None


def seek_zoom_pair(
    runtime: Any, initial: Frame, target: Endpoint, visible: Callable[[Frame], bool], *,
    deadline: float = math.inf, clock: Callable[[], float] = time.monotonic, clicks: int = ZOOM_CLICKS,
) -> tuple[Frame, Frame] | None:
    """Verify the current view and measure progress after each wheel burst or tap."""
    button = MAP_ZOOM_IN_PT if target == "max" else MAP_ZOOM_OUT_PT
    label = "最大" if target == "max" else "最小"
    scale = horizontal_scale_of(runtime)

    def active() -> bool:
        return not runtime.stopped and getattr(runtime, "focus_lost", False) is not True and clock() < deadline

    def on_map(view: Frame | None) -> bool:
        return view is not None and active() and visible(view) and active()

    def capture(*, settle: bool = False) -> Frame | None:
        if settle and active() and callable(getattr(runtime, "sleep", None)):
            runtime.sleep(0.10)
        frame = runtime.capture() if active() else None
        return frame if on_map(frame) else None

    def log_state(message: str) -> None:
        if callable(log := getattr(runtime, "log", None)):
            log(f"地图{label}倍率{message}")

    if not on_map(initial):
        return None
    frame = initial
    fraction = zoom_fraction(frame, scale)
    # Keep the cursor over the map center, away from the toolbar. Check
    # both visibility and actual slider travel between short wheel bursts.
    scroll = getattr(runtime, "scroll", None)
    direction = 1 if target == "max" else -1
    ticks = 0
    if callable(scroll) and fraction is not None and not at_zoom(fraction, target):
        for _ in range(2):
            if not active():
                return None
            remaining = 1. - fraction if target == "max" else fraction
            steps = min(4, max(1, round(remaining * 7)))
            # A full burst that advanced only three detents lost a tick.
            # Compensate only at the hard stop, still verify both frames.
            if ticks == 4 and steps == 4 and target == "max" and .36 <= fraction <= .48:
                steps += 1
            sent = scroll(640, 324, dy=120 * direction, steps=steps, step_interval=.06, post_delay=.22)
            current = capture()
            if current is None:
                return None
            ticks += steps
            frame = current
            before, fraction = fraction, zoom_fraction(frame, scale)
            if (not sent or fraction is None or at_zoom(fraction, target)
                    or direction * (fraction - before) < .05):
                break
        if (ticks and fraction is not None and not at_zoom(fraction, target)
                and abs(fraction - (1 if target == "max" else 0)) <= .12):
            current = capture(settle=True)
            if current is None:
                return None
            frame, fraction = current, zoom_fraction(current, scale)
        if not at_zoom(fraction, target):
            log_state(f"滚轮 {ticks} 格后未到位，改用按钮。")

    for attempt in range(1, _ZOOM_ATTEMPTS + 1):
        # Never accept the input receipt or one frame as proof of zoom.
        # A noisy or moving scene at an end stop only needs re-observation.
        taps = 0
        if not at_zoom(fraction, target):
            for _ in range(clicks):
                if not active() or not click_hud(runtime, *button, post_delay=0.19):
                    return None
                current = capture()
                if current is None:
                    return None
                taps += 1
                frame, fraction = current, zoom_fraction(current, scale)
                if at_zoom(fraction, target):
                    break
        previous = None
        for sample in range(_SETTLE_SAMPLES):
            if sample:
                current = capture(settle=True)
                if current is None:
                    return None
                frame = current
                fraction = zoom_fraction(frame, scale)
            if not at_zoom(fraction, target):
                if not taps:
                    break
                previous = None
            elif previous is not None and stable_pair(previous, frame):
                if not active():
                    return None
                log_state(f"已确认，滚轮 {ticks} 格，补点 {taps} 次。" if ticks or taps else "已到位，跳过切换。")
                return previous, frame
            else:
                previous = snapshot(frame)
        state = "缩放条不可读" if fraction is None else f"滑块位置 {fraction:.0%}"
        if at_zoom(fraction, target):
            state += "，未取得连续稳定画面"
        log_state(f"未确认（第 {attempt}/{_ZOOM_ATTEMPTS} 轮，点击 {taps} 次），{state}。")
    return None
