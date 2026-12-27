"""Bounded search within one open, registered M-map view."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import math
import time
from typing import Any

from maapetit.agent.game_view import click_hud
from maapetit.agent.img_types import Frame
from ._player_adaptive import fuzzy_name_similarity
from ._pose_reprobe import DetailedPanoLocate, _strip_player_mask, observe_marker, registered_name
from .map_zoom import at_zoom, centered, seek_zoom, seek_zoom_pair, zoom_fraction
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


def _center_drag(foot: Direction, hs: float) -> Swipe | None:
    # Keep the nameplate visible through the zoom animation. Aim at the
    # map's zoom focus, with the drag itself safely clear of the HUD.
    x, y = foot
    if centered(foot, hs):
        return None
    dx = round(max(-440 * hs, min(440 * hs, 640 - x)))
    dy = round(max(-270., min(270., 324 - y)))
    sx, sy = 640 - dx // 2, 290 - dy // 2
    return sx, sy, sx + dx, sy + dy


def search_scan(
    runtime: Any, session: MapViewSession, cache: IslandPanoramaCache, frame: Frame, h_rect: Frame,
    probe: Probe, *, predicted_xy: Direction | None, horizontal_scale: float,
    h_swipe_px: int, v_swipe_px: int, max_directed_swipes: int, max_arrow_swipes: int,
    self_name: str | None = None, planet_name: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[DetailedPanoLocate | None, int, str]:
    """One budget for wide acquisition, centering, zoom and full-scale registration."""
    deadline = clock() + SEARCH_SECONDS
    wide = cache.uses_max_zoom

    def visible(view: Frame) -> bool:
        return session.is_visible(view, runtime=runtime)

    if wide:
        overview = seek_zoom(runtime, frame, "min", visible, deadline=deadline, clock=clock)
        if overview is None:
            return None, 0, "min_unconfirmed"
        frame = overview
    else:
        # Legacy wide scans may already be at their capture zoom.
        hit, _ = probe(frame)
        if runtime.stopped or clock() >= deadline:
            return None, 0, "stopped" if runtime.stopped else "timeout"
        if hit is not None:
            return hit, 0, "open"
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

    moves: list[Swipe] = []
    last_arrow: Direction | None = None
    previous: Frame | None = None
    zoom_reference: Frame | None = None
    # The bottom toolbar can hide the marker. Check south, then north.
    checks = iter((v_swipe_px, -2 * v_swipe_px))
    older: Frame | None = None
    name = registered_name(self_name, planet_name)
    fine_adjusted = False
    used = 0
    while not runtime.stopped and clock() < deadline:
        if cache.uses_max_zoom and not at_zoom(zoom_fraction(frame, horizontal_scale), "min" if wide else "max"):
            return None, used, "zoom_changed"
        swipe = None
        if wide:
            marker = observe_marker(
                frame, ocr_fn=getattr(runtime, "ocr", None), self_name=name,
                planet_name=planet_name, horizontal_scale=horizontal_scale,
            )
            arrow = marker.offscreen_dir_xy if marker and marker.offscreen else None
            if marker and marker.found and marker.foot_xy is not None and not marker.offscreen:
                swipe = _center_drag(marker.foot_xy, horizontal_scale)
                if swipe is None:
                    # 边缘景深模糊会改变 OCR。只有居中帧能为本次精定位提供新昵称。
                    name = name or registered_name(marker.discovered_name, planet_name)
                    detail = seek_zoom_pair(runtime, frame, "max", visible, deadline=deadline, clock=clock)
                    if detail is None:
                        return None, used, "max_unconfirmed"
                    zoom_reference, frame = detail
                    wide = False
                    previous = older = last_arrow = None
                    continue
        else:
            hit, arrow = probe(frame)
            if runtime.stopped or clock() >= deadline:
                return None, used, "stopped" if runtime.stopped else "timeout"
            if hit is not None:
                if not cache.uses_max_zoom:
                    return hit, used, "pan" if used else "scan_zoom"
                partial = (hit.zoom_marker is not None and len(hit.candidates_pano) == 1
                           and len(hit.discovered_name) == 1 and hit.discovered_name in (name or ""))
                if name and hit.discovered_name and not partial and fuzzy_name_similarity(hit.discovered_name, name) < 0.5:
                    return None, used, "player_changed"
                # 放大可能将角色推到景深模糊的视口边缘。在同一会话内至多纠正一次。
                if (hit.frame_xy and not fine_adjusted and used < MAX_PANS
                        and (hit.is_blurred or not centered(hit.frame_xy, horizontal_scale, detail=True))):
                    swipe = _center_drag(hit.frame_xy, horizontal_scale)
                    fine_adjusted = True
                    moves.clear()
                if swipe is None:
                    if hit.zoom_marker is not None:
                        # The two settled endpoint frames already share a view.
                        # After a pan the earlier pointer belongs to another ROI.
                        check = zoom_reference
                        if check is None:
                            check = runtime.capture()
                            if runtime.stopped or clock() >= deadline:
                                return None, used, "stopped" if runtime.stopped else "timeout"
                            if check is None or not visible(check) or not at_zoom(zoom_fraction(check, horizontal_scale), "max"):
                                return None, used, "view_changed"
                        if not hit.zoom_marker.confirmed_by(check, horizontal_scale):
                            if partial:
                                return None, used, "player_changed"
                            hit = replace(hit, yaw_known=False)
                    return hit, used, "min_to_max"

        if used >= MAX_PANS:
            return None, used, "pan_limit"
        if older is not None and cache.same_view(older, frame):
            return None, used, "repeated_view"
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
            moves.clear()
        last_arrow = arrow
        if swipe is None:
            if not wide and predicted_xy is not None and max_directed_swipes > 0:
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
        if runtime.swipe(*swipe, duration_ms=300, post_delay=0.25) is False:
            return None, used, "input_rejected"
        used += 1
        zoom_reference = None
        current = _settled_view(runtime, session)
        if current is None:
            return None, used, "map_closed"
        older, previous, frame = previous, frame, current
    return None, used, "stopped" if runtime.stopped else "timeout"
