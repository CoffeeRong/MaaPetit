"""Drive the M-map zoom controls and wait for a stable view before a scan."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import cv2

from maapetit.agent.game_view import scales_of
from maapetit.agent.img_types import Frame
from ..map_zoom import MAP_ZOOM_IN_PT, MapZoomReader, MapZoomReading, click_zoom

ZOOM_CLICKS = 8  # Seven intervals and one spare for a missed tap.


def scan_zoom(runtime: Any, frame: Frame) -> MapZoomReading:
    hs, vs = scales_of(runtime)
    return MapZoomReader().read(
        frame, horizontal_scale=hs, vertical_scale=vs, require_track=True,
    )


def confirm_maximum(
    runtime: Any, initial: Frame, visible: Callable[[Frame], bool], *, clicks: int = ZOOM_CLICKS,
) -> Frame | None:
    """Verify scroll progress, then require two stable captures at the stop."""

    def active() -> bool:
        return not runtime.stopped and getattr(runtime, "focus_lost", False) is not True

    def read() -> Frame | None:
        frame = runtime.capture() if active() else None
        return frame if frame is not None and active() and visible(frame) and active() else None

    if not active() or not visible(initial):
        return None
    current = initial
    zoom = scan_zoom(runtime, initial)
    scroll = getattr(runtime, "scroll", None)
    if callable(scroll):
        for _ in range(2):
            before = zoom.fraction
            if before is None or zoom.at_maximum or not active():
                break
            steps = min(4, max(1, round((1 - before) * 7)))
            sent = scroll(640, 324, dy=120, steps=steps, step_interval=.06, post_delay=.22)
            current = read()
            if current is None:
                return None
            zoom = scan_zoom(runtime, current)
            if not sent or zoom.fraction is None or zoom.fraction - before < .05:
                break

    for _ in range(clicks):
        if zoom.at_maximum:
            break
        if not active() or not click_zoom(runtime, MAP_ZOOM_IN_PT, post_delay=.19):
            return None
        current = read()
        if current is None:
            return None
        zoom = scan_zoom(runtime, current)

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
            zoom = scan_zoom(runtime, current)
        if not zoom.at_maximum:
            last = None
            continue
        h, w = current.shape[:2]
        center = current[h // 4:h * 3 // 4:3, w // 4:w * 3 // 4:3]
        if last is not None and last.shape == center.shape and cv2.absdiff(last, center).mean() <= 2.5:
            return current
        last = center.copy()
    return None
