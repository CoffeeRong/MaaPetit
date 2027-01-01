"""Export pictures from the open M map without creating an island record."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import partial
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import cv2
from maa.custom_action import CustomAction

from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation._panorama_planar import displaced_return, format_grid_fit, stitch_zoom_grid
from maapetit.agent.navigation._panorama_south import SouthEdge
from maapetit.agent.navigation._panorama_sweep import (
    ScanFrameReader, TileReview, compute_outer_border_land_ratios, cropped_border_ratios,
    format_coverage_summary, sweep_2d_grid_adaptive,
)
from maapetit.agent.navigation._panorama_water import SeaModel
from maapetit.agent.navigation.island_cache import default_islands_cache_root
from maapetit.agent.navigation.map_panorama import PANO_VIEWPORT_ROI, same_map_strips
from maapetit.agent.navigation.map_rectify import build_trapezoid_homography
from maapetit.agent.navigation.map_session import MapViewSession, is_map_overlay_frame
from maapetit.agent.navigation.stitch.visibility import transparent_gaps, uid_mask
from maapetit.agent.navigation.stitch.zoom import confirm_maximum
from maapetit.agent.telemetry import record_task_metrics, telemetry_enabled
from ._flat_wasd import capture_wasd, stitch_frames

PICTURE_SOURCES = ("stitch_hd", "stitch_flat")
_Size = tuple[int, int]
_Render = Callable[[], tuple[Frame, dict[str, Any]]]


def map_summary(
    argv: CustomAction.RunArg, metrics: dict[str, object],
) -> Literal["default"] | dict[str, object] | None:
    """Only the two picture modes opt out of the standard action report."""
    params = parse_custom_param(getattr(argv, "custom_action_param", None))
    source = params.get("map_source")
    if source not in PICTURE_SOURCES:
        return "default"
    if params.get("share_stitch_quality") is not True or not telemetry_enabled(allow_legacy=False):
        return None
    # Never forward the task's metric bag or the local quality manifest.
    report: dict[str, object] = {"stitch_mode": "hd" if source == "stitch_hd" else "flat"}
    phase = metrics.get("stitch_phase")
    if phase in ("size", "open", "zoom", "anchor", "capture", "align", "save", "saved"):
        report["stitch_phase"] = phase
    residual = metrics.get("stitch_residual")
    if residual in ("lt1", "1to2", "ge2"):
        report["stitch_residual"] = residual
    if isinstance(checked := metrics.get("stitch_rechecked"), bool):
        report["stitch_rechecked"] = checked
    return report


def _record_fit(quality: dict[str, Any]) -> None:
    # The two solvers use different keys for the same measurement in pixels.
    error = quality.get("residual_median_px", quality.get("median_residual_px"))
    if isinstance(error, (int, float)) and isfinite(error) and error >= 0:
        record_task_metrics(stitch_residual="lt1" if error < 1 else "1to2" if error < 2 else "ge2")
    checks = ("rechecked", "recaptures", "turn_rechecks", "overlap_rechecks", "recovery")
    record_task_metrics(stitch_rechecked=any(quality.get(key) for key in checks))


class UnsupportedResolution(ValueError):
    """The native client, capture and game content have independent dimensions."""


def _sizes(runtime: Any) -> tuple[_Size, _Size, _Size]:
    native = getattr(getattr(runtime, "controller", None), "resolution", None)
    if callable(native):
        native = native()
    viewport = getattr(runtime, "frame_viewport", None)
    capture = getattr(viewport, "frame_size", None)
    content = getattr(viewport, "content_size", None)

    def checked(size: object) -> _Size:
        if isinstance(size, (tuple, list)) and len(size) == 2:
            w, h = size
            if type(w) is int and type(h) is int and w > 0 and h > 0 and w * 9 == h * 16:
                return w, h
        raise UnsupportedResolution(
            f"拼图只支持严格 16:9，游戏客户区 {native}，采集帧 {capture}，有效画面 {content}。"
        )

    return checked(native), checked(capture), checked(content)


def _capture_hd(
    runtime: Any, initial: Frame, visible: Callable[[Frame], bool], native: _Size,
) -> _Render:
    record_task_metrics(stitch_phase="zoom")
    start = confirm_maximum(runtime, initial, visible)
    if start is None:
        raise ValueError("无法确认最大倍率和连续稳定画面")
    reader = ScanFrameReader(runtime, visible, require_max_zoom=True)
    left, top, w, h = PANO_VIEWPORT_ROI

    def crop(frame: Frame) -> Frame:
        return frame[top:top+h, left:left+w]

    def unchanged(a: Frame, b: Frame) -> bool:
        return same_map_strips(crop(a), crop(b))

    # Measured horizontal parallax gradient per pixel on the 720p working frame.
    half = .00018 * (h - 1) / 2
    rect = build_trapezoid_homography(w, h, (1-half)/(1+half), (640-left)/(w-1), normalize_aspect=False)
    dx, dy = (306, 144) if native[1] <= 720 else (340, 160)
    review = TileReview(runtime, crop, reader.read, rect=rect, row_step=dy)
    record_task_metrics(stitch_phase="anchor")
    current = start
    for side, gesture in (("北", (640, 140, 640, 440)), ("西", (260, 290, 980, 290))):
        for _ in range(24):
            view = review.drag(current, gesture, 320, .28)
            if view is None:
                raise ValueError(reader.failure or f"定位{side}边界中断")
            reached = unchanged(current, view)
            current = view
            if reached:
                break
        else:
            raise ValueError(f"未能确认{side}边界")

    water = SeaModel.northwest(crop(current))
    south = SouthEdge(PANO_VIEWPORT_ROI, 1.)
    record_task_metrics(stitch_phase="capture")
    tiles, _, cells, rows, cols, _, reason = sweep_2d_grid_adaptive(
        runtime, current, rows=4, cols=1+ceil(2200/dx), anchor_nw=True,
        half_h=dx//2, half_v=dy//2, max_rows=30, max_cols=16, crop_fn=crop,
        capture=reader.read, unchanged_fn=unchanged, keep_strips=True, observe_tile=south.observe,
        settle_ms=420 if native[1] > 1080 else 350,
        keep_return=partial(displaced_return, rect=rect, sx=dx), model=water, review=review,
    )
    if runtime.stopped or reason == "aborted":
        raise ValueError(reader.failure or "地图拖动中断")
    water = SeaModel.perimeter(tiles, cells) or water
    edges = compute_outer_border_land_ratios(tiles, cells, lambda tile: tile, planar=True, model=water)
    if reason == "max_rows_limit" or (cols >= 16 and max(edges["left"], edges["right"]) >= .12):
        raise ValueError("已达扫描上限，仍未确认地图边界")

    def render(views: list[Frame], tails: SouthEdge | None) -> tuple[Frame, dict[str, Any]]:
        if runtime.stopped:
            raise ValueError("拼图已中止")
        return stitch_zoom_grid(
            views, cells, rect, step=(dx, dy), scale=1., canvas_limit=(8192, 8192),
            south=tails if reason == "physical_edge" else None, model=water,
            private_mask=uid_mask(PANO_VIEWPORT_ROI),
        )

    def compose() -> tuple[Frame, dict[str, Any]]:
        runtime.log(f"高清扫描完成，正在拼接 {len(tiles)} 张图块（{rows} 行）。")
        image, meta = review.stitch(tiles, south, render)
        quality = meta["stitch_quality"]
        # Only the winning exposure set describes the published crop. Its
        # edges can differ from the scan stops, especially after a south extension.
        cropped = cropped_border_ratios(image, rows, cols, 1., model=water)
        quality.update(review.summary(), tile_count=len(tiles), stop=reason, border=edges, cropped_border=cropped)
        for line in format_grid_fit(quality):
            runtime.log(line)
        coverage = format_coverage_summary({"border_land_ratios": cropped, "south_stop_reason": reason})
        runtime.log(f"高清拼图裁切后{coverage}。")
        return image, quality

    return compose


def _capture_flat(runtime: Any, visible: Callable[[Frame], bool]) -> _Render:
    record_task_metrics(stitch_phase="capture")
    rows = capture_wasd(runtime, visible=visible)
    if not rows:
        raise ValueError("平面扫描未完成")

    def compose() -> tuple[Frame, dict[str, Any]]:
        runtime.log(f"平面扫描完成，正在拼接 {sum(map(len, rows))} 张图块（{len(rows)} 行）。")
        image, coverage, quality = stitch_frames(rows, 1., protect_uid=True)
        # This one-shot export owns the frames. Release them before allocating
        # the alpha channel for the corner hidden by the map tabs.
        rows.clear()
        image, missing = transparent_gaps(image, coverage)
        return image, {**quality, "transparent_pixels": missing}

    return compose


def _publish(parent: Path, image: Frame, manifest: dict[str, Any]) -> Path:
    ok, png = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("拼图编码失败")
    manifest.update(size=[image.shape[1], image.shape[0]], sha256=sha256(png).hexdigest())
    encoded = json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2)
    name = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex
    staging = parent / ("." + name)
    result = parent / name
    # A sibling directory inherits the intended Windows ACL and can be renamed
    # on the same volume. Only these two files ever belong to this writer.
    staging.mkdir(parents=True)
    try:
        (staging / "map.png").write_bytes(png)
        (staging / "manifest.json").write_text(encoded, encoding="utf-8")
        staging.rename(result)
    finally:
        if staging.exists():
            (staging / "map.png").unlink(missing_ok=True)
            (staging / "manifest.json").unlink(missing_ok=True)
            staging.rmdir()
    return result / "map.png"


def export_picture(
    runtime: Any, source: str, session: MapViewSession, cache_root: Path | str | None,
) -> Path:
    if source not in PICTURE_SOURCES or runtime.stopped:
        raise ValueError("未开始拼图")
    record_task_metrics(stitch_phase="size")
    # Runtime only knows the actual capture size after the first read.
    first = runtime.capture()
    native, capture, content = _sizes(runtime)
    if first is None or first.shape[:2] != (720, 1280) or runtime.stopped:
        raise UnsupportedResolution("未能确认 1280×720 拼图参考帧。")
    runtime.log(f"游戏客户区 {native[0]}×{native[1]}，采集 {capture[0]}×{capture[1]}，拼图参考帧 1280×720。")

    def visible(frame: Frame) -> bool:
        if _sizes(runtime) != (native, capture, content) or frame.shape[:2] != (720, 1280):
            raise UnsupportedResolution("扫描期间游戏或采集尺寸发生变化，请重新拼图。")
        # Check the same two signals as MapViewSession, with the cheap one first.
        return not runtime.stopped and (is_map_overlay_frame(frame) or session.is_visible(frame, runtime=runtime))

    record_task_metrics(stitch_phase="open")
    with session.open(runtime) as frame:
        if frame is None or not visible(frame):
            raise ValueError("未确认大地图界面")
        compose = (_capture_hd(runtime, frame, visible, native) if source == "stitch_hd"
                   else _capture_flat(runtime, visible))

    # No further camera or keyboard input is needed during the expensive solve.
    if runtime.stopped:
        raise ValueError("拼图已中止")
    record_task_metrics(stitch_phase="align")
    image, quality = compose()
    _record_fit(quality)
    if runtime.stopped:
        raise ValueError("拼图已中止")
    record_task_metrics(stitch_phase="save")
    root = Path(cache_root) if cache_root is not None else default_islands_cache_root()
    path = _publish(root / "_stitches", image, {
        "source": source, "game": native, "capture": capture, "content": content, "quality": quality,
    })
    record_task_metrics(stitch_phase="saved")
    return path
