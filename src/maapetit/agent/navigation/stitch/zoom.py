"""Read the slider throughout a scan, including low-contrast beaches and snow."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import cv2
import numpy as np

from maapetit.agent.game_view import click_hud, horizontal_scale_of, hud_x
from maapetit.agent.img_types import Frame, I16Array, MaskBool
from ..map_zoom import MapZoomReader

MAP_ZOOM_OUT_PT = (47, 439)
MAP_ZOOM_IN_PT = (46, 225)
ZOOM_CLICKS = 8  # Seven intervals and one spare for a missed tap.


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
        at_stop = np.abs(y0 + tops - MapZoomReader.TRACK_TOP_NORM_Y * h) <= span
        candidates = tops[at_stop & cap[tops]]
        if not candidates.size:
            return None
        tip = int(candidates[0])
    if wide[tip + span:tip + 4 * span].sum() < span:
        return None
    top = (y0 + tip) / h
    if not .341 <= top <= .532:
        return None
    bottom = MapZoomReader.TRACK_BOTTOM_NORM_Y
    return min(1., max(0., (bottom - top) / (bottom - MapZoomReader.TRACK_TOP_NORM_Y)))


def maximum(fraction: float | None) -> bool:
    return fraction is not None and fraction >= MapZoomReader.MAX_ZOOM_MIN_FRACTION


def confirm_maximum(
    runtime: Any, initial: Frame, visible: Callable[[Frame], bool], *, clicks: int = ZOOM_CLICKS,
) -> Frame | None:
    """Verify scroll progress, then require two stable captures at the stop."""
    hs = horizontal_scale_of(runtime)

    def active() -> bool:
        return not runtime.stopped and getattr(runtime, "focus_lost", False) is not True

    def read() -> Frame | None:
        frame = runtime.capture() if active() else None
        return frame if frame is not None and active() and visible(frame) and active() else None

    if not active() or not visible(initial):
        return None
    current = initial
    fraction = zoom_fraction(initial, hs)
    scroll = getattr(runtime, "scroll", None)
    if callable(scroll):
        for _ in range(2):
            if fraction is None or maximum(fraction) or not active():
                break
            steps = min(4, max(1, round((1 - fraction) * 7)))
            sent = scroll(640, 324, dy=120, steps=steps, step_interval=.06, post_delay=.22)
            current = read()
            if current is None:
                return None
            before, fraction = fraction, zoom_fraction(current, hs)
            if not sent or fraction is None or fraction - before < .05:
                break

    for _ in range(clicks):
        if maximum(fraction):
            break
        if not active() or not click_hud(runtime, *MAP_ZOOM_IN_PT, post_delay=.19):
            return None
        current = read()
        if current is None:
            return None
        fraction = zoom_fraction(current, hs)

    # Some capture backends reuse their buffer. Copy only the sampled area.
    last = None
    for sample in range(6):
        if not active():
            return None
        if sample:
            runtime.sleep(.10)
            current = read()
            if current is None:
                return None
            fraction = zoom_fraction(current, hs)
        if not maximum(fraction):
            last = None
            continue
        h, w = current.shape[:2]
        center = current[h // 4:h * 3 // 4:3, w // 4:w * 3 // 4:3]
        if last is not None and last.shape == center.shape and cv2.absdiff(last, center).mean() <= 2.5:
            return current
        last = center.copy()
    return None
