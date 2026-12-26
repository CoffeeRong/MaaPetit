"""Bounded search within one open, registered M-map view."""
from __future__ import annotations

from collections.abc import Callable
import math
import time
from typing import Any

from maapetit.agent.game_view import click_hud
from maapetit.agent.img_types import Frame
from ._pose_reprobe import DetailedPanoLocate, _strip_player_mask
from .map_panorama import IslandPanoramaCache, MAP_ZOOM_OUT_PT
from .map_rectify import tile_rectifier
from .map_session import MapViewSession, _settle_center_roi
from .player_locator import compute_directed_swipes


Direction = tuple[float, float]
Swipe = tuple[int, int, int, int]
Probe = Callable[[Frame], tuple[DetailedPanoLocate | None, Direction | None]]

# One budget across arrows, prediction and the two local visibility checks.
# Do not turn the number of tiles used to build a scan into a search budget.
MAX_PANS = 8
SEARCH_SECONDS = 12.0


def compute_offscreen_follow_swipe(
    dir_xy: tuple[float, float], *, h_swipe_px: int = 340, v_swipe_px: int = 160,
    horizontal_scale: float = 1.0,
) -> tuple[int, int, int, int]:
    """根据离屏小箭头指向向量 `(dir_x, dir_y)` 生成**反向**拖拽手指坐标 `(x1, y1, x2, y2)`。

    例：玩家在东 `(+1, 0)` → 从右向左滑 `(810, 290)->(470, 290)`；北 `(0, -1)` → 从上向下滑 `(640, 210)->(640, 370)`。
    21:9 下横向拖拽量按 `horizontal_scale` 映射回压缩归一化帧。
    """
    dx, dy = float(dir_xy[0]), float(dir_xy[1])
    norm = math.hypot(dx, dy)
    if norm < 1e-6:
        return (640, 290, 640, 290)
    hs = min(1.0, max(0.4, float(horizontal_scale)))
    # 按主分量归一化至 1.0，使纯正交与 45° 斜向都能获得饱满有效位移。
    scale_axis = max(abs(dx), abs(dy))
    ux, uy = dx / scale_axis, dy / scale_axis
    hx = max(80.0, min(840.0, float(h_swipe_px)))
    vy = max(60.0, min(360.0, float(v_swipe_px)))
    drag_x, drag_y = -ux * hx, -uy * vy
    x1 = int(max(140, min(1140, round(640.0 - drag_x * 0.5))))
    x2 = int(max(140, min(1140, round(640.0 + drag_x * 0.5))))
    y1 = int(max(100, min(480, round(290.0 - drag_y * 0.5))))
    y2 = int(max(100, min(480, round(290.0 + drag_y * 0.5))))
    if hs < 0.999:
        x1 = int(round(640.0 + (x1 - 640.0) * hs))
        x2 = int(round(640.0 + (x2 - 640.0) * hs))
    return (x1, y1, x2, y2)


def _settled_view(runtime: Any, session: MapViewSession) -> Frame | None:
    if runtime.stopped:
        return None
    frame = runtime.capture()
    if callable(getattr(runtime, "sleep", None)):
        frame = _settle_center_roi(runtime, frame)
    if runtime.stopped or frame is None or not session.is_visible(frame, runtime=runtime):
        return None
    return frame


def _towards_prediction(
    cache: IslandPanoramaCache, frame: Frame, h_rect: Frame, predicted: Direction,
    max_steps: int, hs: float,
) -> list[Swipe]:
    ok, x, y, _ = cache.match_frame(
        frame, min_conf=0.5, tile_preprocessor=tile_rectifier(h_rect), player_mask_fn=_strip_player_mask,
    )
    if not ok:
        return []
    offset, (w, h) = cache.reprobe_geometry(predicted, (x, y))
    return compute_directed_swipes(
        (0.0, 0.0), offset, (w * 0.62, h * 0.62), max_swipes=max_steps, horizontal_scale=hs,
    )


def search_scan(
    runtime: Any, session: MapViewSession, cache: IslandPanoramaCache, frame: Frame, h_rect: Frame,
    probe: Probe, *, predicted_xy: Direction | None, horizontal_scale: float,
    h_swipe_px: int, v_swipe_px: int, max_directed_swipes: int, max_arrow_swipes: int,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[DetailedPanoLocate | None, int, str]:
    """Project each observation before moving. A prediction can guide a drag, never supply a fix."""
    deadline = clock() + SEARCH_SECONDS
    hit, arrow = probe(frame)
    if hit is not None:
        return hit, 0, "open"

    # Earlier spherical scans stored "default" after the caller had already
    # zoomed out. Reproduce that same two-click scale only when needed.
    if callable(getattr(runtime, "click", None)) or (
        hasattr(runtime, "_click_capture") and callable(getattr(runtime, "click_hud", None))
    ):
        for _ in range(2):
            if runtime.stopped or clock() >= deadline:
                return None, 0, "stopped" if runtime.stopped else "timeout"
            click_hud(runtime, *MAP_ZOOM_OUT_PT, post_delay=0.22)
        zoomed = _settled_view(runtime, session)
        if zoomed is None:
            return None, 0, "map_closed"
        frame = zoomed
        hit, arrow = probe(frame)
        if hit is not None:
            return hit, 0, "scan_zoom"

    moves: list[Swipe] = []
    last_arrow: Direction | None = None
    # The bottom toolbar can hide the marker. Look just south, then north
    # of the *original* viewport, without shuttling back to the same frame.
    checks = iter((v_swipe_px, -2 * v_swipe_px))
    previous: Frame | None = None
    for used in range(MAX_PANS):
        if runtime.stopped or clock() >= deadline:
            return None, used, "stopped" if runtime.stopped else "timeout"
        if arrow is not None:
            if max_arrow_swipes <= 0:
                return None, used, "arrow_limit"
            if last_arrow is not None and last_arrow[0] * arrow[0] + last_arrow[1] * arrow[1] < -0.5:
                return None, used, "arrow_reversal"
            swipe = compute_offscreen_follow_swipe(
                arrow, h_swipe_px=h_swipe_px, v_swipe_px=v_swipe_px, horizontal_scale=horizontal_scale,
            )
            if swipe[:2] == swipe[2:]:
                return None, used, "invalid_direction"
            max_arrow_swipes -= 1
            last_arrow = arrow
            moves.clear()
        else:
            last_arrow = None
            if predicted_xy is not None and max_directed_swipes > 0:
                moves = _towards_prediction(cache, frame, h_rect, predicted_xy, max_directed_swipes, horizontal_scale)
                predicted_xy = None
            if moves:
                swipe = moves.pop(0)
            else:
                dy = next(checks, None)
                if dy is None:
                    return None, used, "no_marker"
                swipe = compute_offscreen_follow_swipe((0.0, float(dy)), v_swipe_px=abs(dy))
        if runtime.stopped or clock() >= deadline or not callable(getattr(runtime, "swipe", None)):
            return None, used, "interrupted"
        runtime.swipe(*swipe, duration_ms=300, post_delay=0.25)
        current = _settled_view(runtime, session)
        if current is None:
            return None, used + 1, "map_closed"
        hit, arrow = probe(current)
        if hit is not None:
            return hit, used + 1, "pan"
        if previous is not None and cache.same_view(previous, current):
            return None, used + 1, "repeated_view"
        previous, frame = frame, current
    return None, MAX_PANS, "pan_limit"
