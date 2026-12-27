"""Read the M-map zoom control and wait for a measured, settled endpoint."""
from __future__ import annotations

from collections.abc import Callable
import math
import time
from typing import Any, Literal

import cv2
import numpy as np

from maapetit.agent.game_view import click_hud, horizontal_scale_of, hud_x
from maapetit.agent.img_types import Frame

MAP_ZOOM_OUT_PT = (47, 439)
MAP_ZOOM_IN_PT = (46, 225)
Endpoint = Literal["min", "max"]


def zoom_fraction(frame: Frame, horizontal_scale: float = 1.0) -> float | None:
    """Measure the top of the flat yellow thumb, excluding the background and +/- buttons.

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
    y0 = round(0.335 * h)
    roi = frame[y0:round(0.568 * h), cx - radius:cx + radius, :3]
    yellow = cv2.inRange(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV), np.array([15, 90, 75]), np.array([34, 255, 255]))
    # A vertical filled track can be thin. Only the wide, solid thumb has
    # a long horizontal run across its centre, with a distinct left/right edge.
    half = max(2, round(radius * 0.31))
    band = slice(radius - half, radius + half)
    # The cap is round. Allow a few antialiased pixels at its edges, but
    # require a flat yellow centre and a distinct colour change on both sides.
    colors = roi.astype(np.int16)
    center = np.median(colors[:, band], axis=1).astype(np.int16)
    delta = np.abs(colors - center[:, None, :]).max(axis=2)
    flat = (yellow[:, band] != 0) & (delta[:, band] <= 16)
    runs = flat.mean(axis=1) >= .8
    runs &= (delta[:, :radius-half] > 16).any(axis=1) & (delta[:, radius+half:] > 16).any(axis=1)

    # Beach pixels above the track can form a short yellow run. Search all
    # plausible rows, and check that the colour persists inside the thumb.
    span = max(2, round(.008 * h))
    windows = np.lib.stride_tricks.sliding_window_view(runs, span)
    sustained = windows[:, 0] & windows[:, 1] & (windows.mean(axis=1) >= .75)
    sustained &= np.abs(center[span-1:] - center[:len(windows)]).max(axis=1) <= 25
    # Do not turn the middle of an out-of-range patch into an endpoint.
    starts = sustained & ~np.r_[False, sustained[:-1]]
    tops = (y0 + np.flatnonzero(starts)) / h
    valid = tops[(tops >= .341) & (tops <= .532)]
    if not valid.size:
        return None
    return min(1., max(0., (0.5202 - float(valid[0])) / (0.5202 - 0.3514)))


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


def _stable(before: Frame, after: Frame) -> bool:
    if before.shape != after.shape:
        return False
    h, w = before.shape[:2]
    roi = np.s_[h // 4:h * 3 // 4:3, w // 4:w * 3 // 4:3]
    return float(cv2.absdiff(before[roi], after[roi]).mean()) <= 2.5


def seek_zoom(
    runtime: Any, initial: Frame, target: Endpoint, visible: Callable[[Frame], bool], *,
    deadline: float = math.inf, clock: Callable[[], float] = time.monotonic, max_clicks: int = 10,
) -> Frame | None:
    """Return the latest stable view when the caller only needs one frame."""
    pair = seek_zoom_pair(runtime, initial, target, visible, deadline=deadline, clock=clock, max_clicks=max_clicks)
    return pair[1] if pair is not None else None


def seek_zoom_pair(
    runtime: Any, initial: Frame, target: Endpoint, visible: Callable[[Frame], bool], *,
    deadline: float = math.inf, clock: Callable[[], float] = time.monotonic, max_clicks: int = 10,
) -> tuple[Frame, Frame] | None:
    """Confirm two consecutive endpoint readings and scene stability before using a frame.

    A missing slider, rejected input or a lost map never counts as a zoom
    transition. The caller owns the map session, including its close action.
    """
    hs = horizontal_scale_of(runtime)
    frame, previous = initial, None
    clicks = missing = stalled = 0
    last: float | None = None
    button = MAP_ZOOM_IN_PT if target == "max" else MAP_ZOOM_OUT_PT
    for _ in range(20):
        if runtime.stopped or clock() >= deadline or frame is None or not visible(frame):
            return None
        fraction = zoom_fraction(frame, hs)
        if at_zoom(fraction, target):
            if previous is not None and _stable(previous, frame):
                return previous, frame
            previous = frame.copy()
        else:
            previous = None
        if fraction is None:
            missing += 1
            if missing >= 3:
                return None
        elif previous is None:
            missing = 0
            stalled = stalled + 1 if last is not None and abs(fraction - last) < 0.015 else 0
            last = fraction
            if stalled >= 4 or clicks >= max_clicks or runtime.stopped or clock() >= deadline:
                return None
            if not click_hud(runtime, *button, post_delay=0.19):
                return None
            clicks += 1
        if (previous is not None or fraction is None) and callable(getattr(runtime, "sleep", None)):
            runtime.sleep(0.10)
        if runtime.stopped or clock() >= deadline:
            return None
        frame = runtime.capture()
    return None
