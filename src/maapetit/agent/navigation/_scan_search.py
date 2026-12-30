"""Bounded search within one open, registered M-map view."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import math
import time
from typing import Any

from maapetit.agent.frame_clock import captured_ms, snapshot
from maapetit.agent.game_view import click_hud
from maapetit.agent.img_types import Frame
from ._player_adaptive import AdaptivePlayerResult
from ._pose_reprobe import DetailedPanoLocate, _strip_player_mask, observe_marker
from ._scan_player import ScanPlayer
from .map_zoom import at_zoom, centered, seek_zoom, seek_zoom_pair, stable_pair, zoom_fraction
from .map_panorama import IslandPanoramaCache, MAP_ZOOM_OUT_PT
from .map_rectify import tile_rectifier
from .map_session import MapViewSession, _settle_center_roi
from .player_locator import compute_directed_swipes


Direction = tuple[float, float]
Swipe = tuple[int, int, int, int]
Probe = Callable[[Frame], tuple[DetailedPanoLocate | None, Direction | None]]

# Independent stage ceilings plus a hard cap. A pan never renews a stage.
MAX_PANS = 8
SEARCH_SECONDS = 49.0
_STAGE_SECONDS = {"shrink": 10., "sweep": 12., "center": 8., "magnify": 10., "project": 10., "verify": 3.}


class _SearchBudget:
    def __init__(self, clock: Callable[[], float], stage: str):
        self._clock = clock
        self._start = self._since = clock()
        self.elapsed: dict[str, int] = {}
        self.stage = stage

    @property
    def deadline(self) -> float:
        # Reserve the final check even after slow zoom retries.
        reserve = 0 if self.stage == "verify" else _STAGE_SECONDS["verify"]
        return min(self._start + SEARCH_SECONDS - reserve, self._since + _STAGE_SECONDS[self.stage])

    def record(self) -> None:
        now = self._clock()
        # Difference rounded endpoints, keeping the same origin as the
        # outer perf_counter_ns() clock. No gaps or per-stage rounding loss.
        ms = int(now * 1000) - int(self._since * 1000)
        self.elapsed[self.stage] = self.elapsed.get(self.stage, 0) + ms
        self._since = now

    def enter(self, stage: str) -> None:
        self.record()
        self.stage = stage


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


class _OverviewCenter:
    """Detect a clamped map axis from repeated attempts on the same player."""

    def __init__(self, hs: float, prior: Direction = (0., 0.)):
        self._hs = hs
        self._prior = prior
        self._previous: Direction | None = None
        self._stuck = [0, 0]
        self._attempted = (False, False)
        self._limit = [0., 0.]
        self._bearing: tuple[str, Direction] | None = None

    def boundary(self) -> Direction:
        return self._limit[0], self._limit[1]

    def _paired(self, marker: AdaptivePlayerResult | None, point: Direction) -> bool:
        previous, self._bearing = self._bearing, None
        if (marker is None or marker.ambiguous or marker.offscreen or marker.source != "arrow"
                or not marker.arrow_xy or len(marker.discovered_name) < 2 or len(marker.candidates) != 1
                or not marker.selected_plate):
            return False
        x, y, w, h = marker.selected_plate
        if x < 100 * self._hs or x + w > 1280 - 100 * self._hs or y <= 90 or y + h >= 482:
            return False
        offset = ((marker.arrow_xy[0] - point[0]) / self._hs, marker.arrow_xy[1] - point[1])
        name = marker.discovered_name.casefold()
        self._bearing = name, offset
        return previous is not None and previous[0] == name and math.dist(previous[1], offset) <= 4

    def drag(self, point: Direction, marker: AdaptivePlayerResult | None = None) -> Swipe | None:
        paired = self._paired(marker, point)
        last = self._previous
        self._previous = point
        x, y = point
        if last is not None:
            # At a physical stop a drag may still move the other axis. Let
            # that one settle independently. Never zoom a clipped nameplate.
            for axis, tolerance in enumerate((18 * self._hs, 11)):
                if abs(last[axis] - point[axis]) > tolerance:
                    self._stuck[axis] = 0
                    self._limit[axis] = 0.
                elif self._attempted[axis]:
                    self._stuck[axis] += 1
                    # Reuse only a recent same-side limit after the same
                    # named pointer has failed to move in this session.
                    offset = point[axis] - (640., 324.)[axis]
                    if (paired and self._prior[axis] * offset > 0
                            and abs(self._prior[axis]-offset) <= 2 * tolerance):
                        self._stuck[axis] = 2
            # At the outer beach the physical stop is farther from the
            # zoom focus. A name alone cannot expand this capture window.
            limit = 390 if paired else 246
            if self._stuck[0] >= 2 and abs(x - 640) <= limit * self._hs:
                if paired:
                    self._limit[0] = x - 640
                x = 640.
            if self._stuck[1] >= 2 and (196 <= y <= 406 or (paired and 164 <= y <= 450)):
                if paired:
                    self._limit[1] = y - 324
                y = 324.
        swipe = _center_drag((x, y), self._hs)
        if swipe:
            self._attempted = (swipe[0] != swipe[2], swipe[1] != swipe[3])
        return swipe

    def detail_drag(self, hit: DetailedPanoLocate, name: str | None) -> Swipe | None:
        if not hit.frame_xy:
            return None
        x, y = hit.frame_xy
        marker = hit.zoom_marker
        if (marker and self._bearing and name and self._bearing[0] == name.casefold()
                and hit.discovered_name.casefold() == name.casefold() and not hit.ambiguous
                and len(hit.candidates_pano) == 1 and hit.confidence >= .8 and not hit.is_blurred):
            left, top, width, height = marker.plate
            if (left >= 100 * self._hs and left + width <= 1280 - 100 * self._hs
                    and top > 90 and top + height < 482 and y < 482):
                if (x - 640) * self._limit[0] > 0:
                    x = 640.
                if (y - 324) * self._limit[1] > 0:
                    y = 324.
                if centered((x, y), self._hs, detail=True):
                    return None
        # After magnification use short corrections so the label stays on screen.
        return _center_drag((640 + max(-220*self._hs, min(220*self._hs, x-640)),
                             324 + max(-135., min(135., y-324))), self._hs)


class _OverviewSweep:
    """Uncover the toolbar corner, then check adjacent rows within the same M view."""

    def __init__(
        self, cache: IslandPanoramaCache, predicted: Direction | None, hs: float, dx: int, dy: int,
        *, search_hint: Direction | None = None,
    ) -> None:
        # Aim the first drag at the chosen area only if the initial view
        # has no player. The overview scale is approximate, so keep the
        # full sweep as fallback and never use this point for registration.
        target = predicted if predicted is not None else search_hint
        x, y = cache.reprobe_geometry(target, None)[0] if target is not None else (-1., 1.)
        self._first: Swipe | None = None
        if search_hint is not None and predicted is None:
            # Limit the first move to two normal pans on each axis. Small
            # hints near the map centre should not send the view to an edge.
            cap_x, cap_y = min(840, 2 * dx), min(360, 2 * dy)
            sx = round(max(-cap_x, min(cap_x, x * .5)) * hs)
            sy = round(max(-cap_y, min(cap_y, y * .5)))
            if abs(sx) >= 50 * hs or abs(sy) >= 40:
                cx, cy = 640 + sx // 2, 290 + sy // 2
                self._first = (cx, cy, cx - sx, cy - sy)
        side = -1 if x <= 0 else 1
        row = 1 if y >= 0 else -1
        vertical = (0, row, dx, dy)
        diagonal = (side, row, dx, 2 * dy)
        # At overview zoom the expected displacement is roughly half of
        # the camera offset. Reorder only when the diagonal is closer on
        # both axes. The second endpoint and all later pans stay unchanged.
        bounds = cache.localization_bounds if predicted is not None else None
        corner = (bounds is not None and predicted is not None and bounds.includes(*predicted)
                  and abs(x) > dx and abs(y) > 3 * dy)
        first, second = (diagonal, vertical) if corner else (vertical, diagonal)
        self._steps = iter((
            first, second,
            (0, row, dx, 2 * dy),
            (-side, 0, 2 * dx, dy),
            (0, -row, dx, 2 * dy),
            (side, 0, 2 * dx, dy),
            (0, -row, dx, 2 * dy),
            (-side, 0, 2 * dx, dy),
        ))
        self._hs = hs
        self._last = (0, 0)

    def next_swipe(self, stalled: bool) -> Swipe | None:
        if self._first is not None:
            drag, self._first = self._first, None
            return drag
        for x, y, width, height in self._steps:
            if stalled:
                # At an edge move along it instead of repeating a clamped drag.
                if x == self._last[0]:
                    x = 0
                if y == self._last[1]:
                    y = 0
                if not (x or y):
                    continue
            self._last = (x, y)
            return compute_offscreen_follow_swipe(
                (x, y), h_swipe_px=width, v_swipe_px=height, horizontal_scale=self._hs,
            )
        return None


def _covered_position(
    hit: DetailedPanoLocate, reference: DetailedPanoLocate | None, name: str,
    prediction: Direction | None, cache: IslandPanoramaCache, hs: float,
) -> DetailedPanoLocate | None:
    """A covered arrow can confirm a position, never a heading or an initial identity."""
    alignment = cache.localization_bounds
    if not prediction or not alignment or not reference or not name:
        return None
    for sample in (hit, reference):
        if (sample.source != "covered" or sample.ambiguous or sample.offscreen or sample.is_blurred
                or sample.discovered_name.casefold() != name or len(sample.candidates_pano) != 1
                or not sample.pano_xy or not alignment.includes(*sample.pano_xy) or sample.confidence < .70
                or not centered(sample.frame_xy, hs, detail=True)
                or math.dist(sample.pano_xy, prediction) > 6 * alignment.cell_px):
            return None
    if (not hit.pano_xy or not reference.pano_xy or not hit.frame_xy or not reference.frame_xy
            or math.dist(hit.frame_xy, reference.frame_xy) > 4
            or math.dist(hit.pano_xy, reference.pano_xy) > .35 * alignment.cell_px):
        return None
    return replace(hit, source="name_only", yaw_known=False, zoom_marker=None,
                   confidence=min(hit.confidence, reference.confidence))


def _verified_detail(
    frame: Frame, current: Frame, cache: IslandPanoramaCache, name: str, predicted: Direction,
    probe: Probe, hs: float,
) -> DetailedPanoLocate | None:
    """An already magnified map can skip zooming only with a new, corroborated named pointer."""
    alignment = cache.localization_bounds
    if (alignment is None or not at_zoom(zoom_fraction(current, hs), "max")
            or not stable_pair(frame, current)):
        return None
    hit, _ = probe(current)
    if (not hit or not _named_arrow(hit, name, .8)
            or not hit.pano_xy or not alignment.includes(*hit.pano_xy)
            or math.dist(hit.pano_xy, predicted) > 3 * alignment.cell_px
            or not centered(hit.frame_xy, hs, detail=True)
            or hit.captured_ms is None or hit.captured_ms != captured_ms(current)
            or not hit.zoom_marker or not hit.zoom_marker.same_plate(current, frame)
            or not hit.zoom_marker.confirmed_by(frame, hs)):
        return None
    return hit


def _named_arrow(hit: DetailedPanoLocate, name: str, minimum: float) -> bool:
    if len(hit.candidates_pano) != 1 or not hit.pano_xy:
        return False
    candidate, x, y = hit.candidates_pano[0]
    # The detailed locator rounds candidate coordinates to hundredths of a pixel.
    return bool(hit.source == "arrow" and hit.zoom_marker and hit.yaw_known and math.isfinite(hit.yaw_deg)
                and not hit.ambiguous and not hit.offscreen and not hit.is_blurred
                and minimum <= hit.confidence <= 1. and math.dist((x, y), hit.pano_xy) <= .01
                and candidate.casefold() == name.casefold()
                and len(name) >= 2 and hit.discovered_name.casefold() == name.casefold())


def search_scan(
    runtime: Any, session: MapViewSession, cache: IslandPanoramaCache, frame: Frame, h_rect: Frame,
    probe: Probe, *, predicted_xy: Direction | None, horizontal_scale: float,
    h_swipe_px: int, v_swipe_px: int, max_directed_swipes: int, max_arrow_swipes: int,
    self_name: str | None = None, planet_name: str | None = None, player: ScanPlayer | None = None,
    search_hint: Direction | None = None, motion_xy: Direction | None = None, clock: Callable[[], float] = time.monotonic,
) -> tuple[DetailedPanoLocate | None, int, str]:
    """Acquire and verify one identity within a single map session."""
    budget = _SearchBudget(clock, "shrink" if cache.uses_max_zoom else "project")
    player = player or ScanPlayer(self_name, planet_name, horizontal_scale)
    name = player.name
    anchor = predicted_xy
    prior, tile = cache.take_overview(name or "", horizontal_scale, anchor)
    center = _OverviewCenter(horizontal_scale, prior)

    def interrupted() -> bool:
        return bool(runtime.stopped) or getattr(runtime, "focus_lost", False) is True

    def finish(hit: DetailedPanoLocate | None, count: int, state: str) -> tuple[DetailedPanoLocate | None, int, str]:
        if interrupted():
            hit, state = None, "stopped"
        elif clock() >= budget.deadline:
            hit, state = None, f"timeout_{budget.stage}"
        elif hit and hit.pano_xy and name and state == "min_to_max" and _named_arrow(hit, name, .8):
            fresh = player.overview_tile()
            if fresh is not None or any(center.boundary()):
                cache.remember_overview(name, horizontal_scale, hit.pano_xy, center.boundary(), fresh)
        budget.record()
        if callable(log := getattr(runtime, "log", None)):
            log(f"扫描地图定位 {state}，分段耗时(ms)={budget.elapsed}", detail=True)
        player.finish(state, budget.elapsed)
        return hit, count, state

    wide = cache.uses_max_zoom

    def visible(view: Frame) -> bool:
        return session.is_visible(view, runtime=runtime)

    if (wide and predicted_xy and player.name and len(player.name) >= 2 and cache.localization_bounds
            and captured_ms(frame) is not None and at_zoom(zoom_fraction(frame, horizontal_scale), "max")
            and not runtime.stopped and getattr(runtime, "focus_lost", False) is not True
            and clock() < budget.deadline and visible(frame)):
        original = snapshot(frame)
        current = runtime.capture()
        if (current is None or runtime.stopped or clock() >= budget.deadline
                or getattr(runtime, "focus_lost", False) is True or not visible(current)):
            return finish(None, 0, "view_changed")
        verified = _verified_detail(original, current, cache, player.name, predicted_xy, probe, horizontal_scale)
        if verified:
            return finish(verified, 0, "verified_max")
        if player.ambiguous:
            return finish(None, 0, "player_changed")
        # Fallback shares the original deadline. Never spend another pan or
        # another map opening on a failed fast path.
        player.reset_detail()
        frame = current
    if wide:
        if interrupted() or clock() >= budget.deadline:
            return finish(None, 0, "interrupted")
        overview = seek_zoom(runtime, frame, "min", visible, deadline=budget.deadline, clock=clock)
        if overview is None:
            return finish(None, 0, "min_unconfirmed")
        if clock() >= budget.deadline or runtime.stopped:
            return finish(None, 0, "timeout")
        budget.enter("sweep")
        frame = overview
    else:
        # Legacy wide scans may already be at their capture zoom.
        hit, _ = probe(frame)
        if runtime.stopped or clock() >= budget.deadline:
            return finish(None, 0, "stopped" if runtime.stopped else "timeout")
        if hit is not None:
            return finish(hit, 0, "open")
        if callable(getattr(runtime, "click", None)) or (
            hasattr(runtime, "_click_capture") and callable(getattr(runtime, "click_hud", None))
        ):
            for _ in range(2):
                if runtime.stopped or clock() >= budget.deadline:
                    return finish(None, 0, "stopped" if runtime.stopped else "timeout")
                click_hud(runtime, *MAP_ZOOM_OUT_PT, post_delay=0.22)
            zoomed = _settled_view(runtime, session)
            if zoomed is None:
                return finish(None, 0, "map_closed")
            frame = zoomed

    moves: list[Swipe] = []
    last_arrow: Direction | None = None
    previous: Frame | None = None
    zoom_reference: Frame | None = None
    sweep = _OverviewSweep(
        cache, motion_xy or predicted_xy, horizontal_scale, h_swipe_px, v_swipe_px, search_hint=search_hint,
    ) if wide else None
    if wide and search_hint is not None and callable(log := getattr(runtime, "log", None)):
        log("已设置大致起点，优先搜索附近区域，仍需确认本人位置。", detail=True)
    # Only the overview warrants an extended search. Keep detail retries local.
    checks = iter((v_swipe_px, -2 * v_swipe_px))
    older: Frame | None = None
    adjustment: Direction | None = None
    pointer_rechecks = 0
    arrow_used = 0
    directed_used = 0
    hint_zoom = False
    hint_pan = False
    revisiting = False
    last_hint = ""
    fine_adjusted = False
    used = 0
    while not interrupted() and clock() < budget.deadline:
        if cache.uses_max_zoom and not at_zoom(zoom_fraction(frame, horizontal_scale), "min" if wide else "max"):
            return finish(None, used, "zoom_changed")
        swipe = None
        if wide:
            marker = observe_marker(
                frame, ocr_fn=getattr(runtime, "ocr", None), self_name=name,
                planet_name=planet_name, horizontal_scale=horizontal_scale, player=player,
            )
            if interrupted() or clock() >= budget.deadline:
                return finish(None, used, "stopped" if runtime.stopped else "timeout")
            if callable(log := getattr(runtime, "log", None)):
                log(f"扫描地图粗定位（{used}/{MAX_PANS}）{player.status}", detail=True)
            if player.ambiguous:
                return finish(None, used, "player_changed")
            # A full name without its pointer is only a search hint. Recheck
            # locally, never promote it to a fix or sweep past it repeatedly.
            plate = getattr(player, "unverified_plate", None)
            # Try the preceding confirmed crop only on entry and the first
            # directed pan. A hit may guide centering but never supplies a fix.
            guide = None
            if marker is None and plate is None and tile is not None and name and (used <= 1 or revisiting):
                guide = player.revisit(frame, tile)
                if interrupted() or clock() >= budget.deadline:
                    return finish(None, used, "interrupted")
                if player.ambiguous:
                    return finish(None, used, "player_changed")
                if guide:
                    revisiting = True
                    last_hint = name.casefold()
                    if callable(log := getattr(runtime, "log", None)):
                        log("上次名牌与当前指针吻合，仅引导镜头，放大后重新核对。", detail=True)
                elif revisiting:
                    return finish(None, used, "pointer_unconfirmed")
            if last_hint and marker and (marker.discovered_name or "").casefold() != last_hint:
                return finish(None, used, "player_changed")
            if marker is None and plate is not None and name and player.name:
                alignment = cache.localization_bounds
                if alignment and (not predicted_xy or alignment.includes(*predicted_xy)):
                    point = player.paired_hint()
                    if point and not hint_pan and not centered(point, horizontal_scale):
                        swipe = _center_drag(point, horizontal_scale)
                        hint_pan = True
                        pointer_rechecks = 0
                    elif point and not centered(point, horizontal_scale):
                        return finish(None, used, "pointer_unconfirmed")
                    elif point:
                        hint_zoom = True
                        if callable(log := getattr(runtime, "log", None)):
                            log("同名双帧稳定，仅放大复核指针和预测位置。", detail=True)
            if pointer_rechecks >= 2 and not hint_zoom and swipe is None and (not marker or not marker.found):
                return finish(None, used, "pointer_unconfirmed")
            if marker is None and plate is not None and swipe is None and not hint_zoom:
                hint, (x, y, w, h) = plate
                if last_hint and hint.casefold() != last_hint:
                    return finish(None, used, "player_changed")
                pointer_rechecks += 1
                if pointer_rechecks == 1:
                    last_hint = hint.casefold()
                    again = _settled_view(runtime, session)
                    if again is None:
                        return finish(None, used, "map_closed")
                    frame = again
                    continue
                swipe = compute_offscreen_follow_swipe(
                    (x + w / 2 - 640 or 1., y + h / 2 - 324 or 1.),
                    h_swipe_px=100, v_swipe_px=72, horizontal_scale=horizontal_scale,
                )
            arrow = marker.offscreen_dir_xy if marker and marker.offscreen else None
            if guide is not None:
                if budget.stage == "sweep":
                    budget.enter("center")
                swipe = center.drag(guide)
                hint_zoom = swipe is None
            elif marker and marker.found and marker.foot_xy is not None and not marker.offscreen:
                if budget.stage == "sweep":
                    budget.enter("center")
                swipe = center.drag(marker.foot_xy, marker)
            else:
                center = _OverviewCenter(horizontal_scale, prior)
            if hint_zoom or (marker and marker.found and marker.foot_xy is not None and not marker.offscreen and swipe is None):
                if marker and marker.foot_xy is not None:
                    if not centered(marker.foot_xy, horizontal_scale) and callable(log := getattr(runtime, "log", None)):
                        log("扫描地图已到拖动边界，保留当前玩家并放大复核。", detail=True)
                    name = player.name or marker.discovered_name
                budget.enter("magnify")
                detail = seek_zoom_pair(runtime, frame, "max", visible, deadline=budget.deadline, clock=clock)
                if detail is None:
                    return finish(None, used, "max_unconfirmed")
                if clock() >= budget.deadline or runtime.stopped:
                    return finish(None, used, "timeout")
                budget.enter("project")
                zoom_reference, frame = detail
                # The player may disappear behind the HUD when zooming
                # at a map boundary. First look along the clamped axis.
                if marker and marker.foot_xy is not None and not centered(marker.foot_xy, horizontal_scale):
                    x, y = marker.foot_xy
                    dx = 0. if centered((x, 324.), horizontal_scale) else (x - 640) / max(.4, horizontal_scale)
                    dy = 0. if centered((640., y), horizontal_scale) else y - 324
                    recovery = compute_offscreen_follow_swipe(
                        (dx, dy), h_swipe_px=h_swipe_px, v_swipe_px=v_swipe_px,
                        horizontal_scale=horizontal_scale,
                    )
                    a, b, c, d = recovery
                    moves = [recovery, (a, b, (a + c) // 2, (b + d) // 2)][:max(0, max_directed_swipes - directed_used)]
                wide = False
                previous = older = last_arrow = None
                continue
        else:
            hit, arrow = probe(frame)
            if callable(log := getattr(runtime, "log", None)):
                outcome = "matched" if hit else "offscreen" if arrow else "miss"
                log(f"扫描地图精定位（{used}/{MAX_PANS}）{player.status},projection={outcome}", detail=True)
            if player.ambiguous:
                return finish(None, used, "player_changed")
            if runtime.stopped or clock() >= budget.deadline:
                return finish(None, used, "stopped" if runtime.stopped else "timeout")
            if hit is not None:
                if not cache.uses_max_zoom:
                    return finish(hit, used, "pan" if used else "scan_zoom")
                if hit.ambiguous or hit.offscreen:
                    return finish(None, used, "player_changed")
                if hit.source == "covered":
                    if revisiting or not hint_zoom or not anchor or zoom_reference is None or zoom_reference is frame:
                        return finish(None, used, "pointer_unconfirmed")
                    budget.enter("verify")
                    second, _ = probe(zoom_reference)
                    position = _covered_position(hit, second, last_hint, anchor, cache, horizontal_scale)
                    if position is None:
                        return finish(None, used, "pointer_unconfirmed")
                    if callable(log := getattr(runtime, "log", None)):
                        log("指针被遮挡，双帧名牌、角色图标和地图配准一致，仅确认位置。", detail=True)
                    return finish(position, used, "covered_position")
                if hint_zoom or revisiting:
                    alignment = cache.localization_bounds
                    if (not alignment or not hit.pano_xy
                            or not alignment.includes(*hit.pano_xy)
                            or (anchor and math.dist(hit.pano_xy, anchor) > 12 * alignment.cell_px)
                            or (not anchor and (hit.confidence < .8
                                                     or not centered(hit.frame_xy, horizontal_scale, detail=True)))
                            or not _named_arrow(hit, last_hint, .7)):
                        return finish(None, used, "pointer_unconfirmed")
                partial = (hit.zoom_marker is not None and len(hit.candidates_pano) == 1
                           and len(hit.discovered_name) == 1 and hit.discovered_name in (name or ""))
                if name and not partial and (len(hit.discovered_name) == 1
                                             or hit.discovered_name.casefold() != name.casefold()):
                    return finish(None, used, "player_changed")
                # 只做一次精调，越过中心时允许再做一次反向减幅。
                if (hit.frame_xy and not fine_adjusted and used < MAX_PANS
                        and (hit.is_blurred or not centered(hit.frame_xy, horizontal_scale, detail=True))):
                    swipe = center.detail_drag(hit, name)
                    adjustment = hit.frame_xy if swipe else None
                    fine_adjusted = True
                    moves.clear()
                elif adjustment and hit.frame_xy and used < MAX_PANS:
                    # One smaller correction if the first one crossed the focus.
                    x, y = hit.frame_xy
                    reverse_x = (x - 640) * (adjustment[0] - 640) < 0
                    reverse_y = (y - 324) * (adjustment[1] - 324) < 0
                    if not centered((x, y), horizontal_scale, detail=True) and (reverse_x or reverse_y):
                        swipe = _center_drag((640 + (x - 640) * .5 if reverse_x else 640.,
                                              324 + (y - 324) * .5 if reverse_y else 324.), horizontal_scale)
                    adjustment = None
                if swipe is None:
                    if ((hit.source == "name_only" or partial)
                            and not centered(hit.frame_xy, horizontal_scale, detail=True)):
                        return finish(None, used, "player_changed")
                    budget.enter("verify")
                    position_only = None
                    if hit.source == "name_only":
                        # Occlusion can place a valid name over another tree or
                        # player. Re-project the other stable frame independently.
                        check = zoom_reference if zoom_reference is not None else runtime.capture()
                        if (check is None or runtime.stopped or clock() >= budget.deadline or not visible(check)
                                or not at_zoom(zoom_fraction(check, horizontal_scale), "max")):
                            return finish(None, used, "view_changed")
                        second, _ = probe(check)
                        if runtime.stopped or clock() >= budget.deadline:
                            return finish(None, used, "stopped" if runtime.stopped else "timeout")
                        alignment = cache.localization_bounds
                        if (not name or len(name) < 2 or not alignment or not hit.pano_xy or not second
                                or not second.pano_xy or second.ambiguous or second.offscreen
                                or second.discovered_name.casefold() != name.casefold()
                                or not centered(second.frame_xy, horizontal_scale, detail=True)
                                or math.dist(hit.pano_xy, second.pano_xy) > .65 * alignment.cell_px):
                            return finish(None, used, "player_changed")
                        hit = replace(hit, yaw_known=False, confidence=min(hit.confidence, second.confidence))
                        # The final settled frame can lose just the cone. A
                        # named projection in the other frame still needs a
                        # second matching arrow, never a cached heading.
                        if (second.source == "arrow" and second.zoom_marker and second.yaw_known
                                and not second.is_blurred and second.zoom_marker.same_plate(check, frame)):
                            position_only = hit
                            hit = replace(second, confidence=hit.confidence)
                            frame, zoom_reference = check, None
                    if hit.zoom_marker is not None:
                        # The two settled endpoint frames already share a view.
                        # After a pan the earlier pointer belongs to another ROI.
                        check = zoom_reference
                        if check is None:
                            check = runtime.capture()
                            if runtime.stopped or clock() >= budget.deadline:
                                return finish(None, used, "stopped" if runtime.stopped else "timeout")
                            if check is None or not visible(check) or not at_zoom(zoom_fraction(check, horizontal_scale), "max"):
                                return finish(None, used, "view_changed")
                        if not hit.zoom_marker.same_plate(frame, check):
                            return finish(None, used, "view_changed")
                        if not hit.zoom_marker.confirmed_by(check, horizontal_scale):
                            if partial or hint_zoom or revisiting:
                                return finish(None, used, "player_changed")
                            if callable(log := getattr(runtime, "log", None)):
                                log("扫描地图朝向未通过双帧复核，保留位置并拒绝本次朝向。", detail=True)
                            hit = position_only or replace(hit, yaw_known=False)
                    return finish(hit, used, "min_to_max")

        if used >= MAX_PANS:
            return finish(None, used, "pan_limit")
        stalled = bool(wide and previous is not None and cache.same_view(previous, frame))
        if older is not None and cache.same_view(older, frame) and (
            not wide or stalled or swipe is not None or arrow is not None
        ):
            return finish(None, used, "repeated_view")
        if arrow is not None:
            if arrow_used >= max_arrow_swipes:
                return finish(None, used, "arrow_limit")
            if last_arrow is not None and last_arrow[0] * arrow[0] + last_arrow[1] * arrow[1] < -0.5:
                return finish(None, used, "arrow_reversal")
            swipe = compute_offscreen_follow_swipe(
                arrow, h_swipe_px=h_swipe_px, v_swipe_px=v_swipe_px, horizontal_scale=horizontal_scale,
            )
            if swipe[:2] == swipe[2:]:
                return finish(None, used, "invalid_direction")
            arrow_used += 1
            moves.clear()
        last_arrow = arrow
        if swipe is None:
            # The previous observation gates identity. Odometry supplies only a
            # second search direction and shares the original pan/deadline budget.
            if not wide and not moves and motion_xy is not None and directed_used < max_directed_swipes:
                moves = _towards_prediction(cache, frame, h_rect, motion_xy, 1, horizontal_scale)
                motion_xy = None
            if not wide and not moves and predicted_xy is not None and directed_used < max_directed_swipes:
                moves = _towards_prediction(cache, frame, h_rect, predicted_xy, max_directed_swipes - directed_used, horizontal_scale)
                predicted_xy = None
            if moves:
                swipe = moves.pop(0)
                directed_used += 1
            elif wide and sweep is not None:
                swipe = sweep.next_swipe(stalled)
                if swipe is None:
                    return finish(None, used, "no_marker")
            else:
                dy = next(checks, None)
                if dy is None:
                    return finish(None, used, "no_marker")
                swipe = compute_offscreen_follow_swipe((0.0, float(dy)), v_swipe_px=abs(dy))
        if interrupted() or clock() >= budget.deadline or not callable(getattr(runtime, "swipe", None)):
            return finish(None, used, "interrupted")
        if runtime.swipe(*swipe, duration_ms=300, post_delay=0.25) is False:
            return finish(None, used, "input_rejected")
        used += 1
        zoom_reference = None
        current = _settled_view(runtime, session)
        if current is None:
            return finish(None, used, "map_closed")
        older, previous, frame = previous, frame, current
    return finish(None, used, "stopped" if runtime.stopped else "timeout")
