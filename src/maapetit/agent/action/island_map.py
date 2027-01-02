"""岛屿地图初始化/重建（`maapetit.island_map_init`）与增量更新（`maapetit.island_map_update`）。

职责边界（阶段 1）：
- 在 `M` 地图最小倍率保留岛屿缩略图，最大倍率自适应蛇形扫描并拼接 + 玩家掩膜；
- 生成加权 A* 栅格（`grid.npz`）与树/果树/建筑清单（`objects.json`）；
- 可选沿最长空旷 LOS 方向执行短距安全自动标定（`StallDetector` 触发立即丢弃回退默认值）；
- 更新模式与旧底图配准对齐，保留 `user_overrides.json`、`calibration.json` 与摇果后 `fruit` 树种；
- 全部工件原子写入 `cache/islands/<island_id>/`，并可选导出全英文图例 `diagnostic_map.png`。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import datetime as _dt
import math
import hashlib
from functools import partial
from pathlib import Path
import shutil
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from maa.custom_action import CustomAction

from maapetit.agent.img_types import Frame, MaskBool, U8Array
from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.diagnostics import save_image
from maapetit.agent.file_io import write_json
from maapetit.agent.navigation.tree_canopy import recheck_registered_trees
from maapetit.agent.navigation.tree_review import merge_scan_trees, refresh_approach_points as _refresh_approach_points
from maapetit.agent.navigation.cache_access import CacheAccess, CacheSnapshot
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings
from maapetit.agent.navigation.terrain_evidence import terrain_evidence
from maapetit.agent.navigation.scan_identity import incompatible, same_world, switched_mode, terrain_stamp
from maapetit.agent.game_view import click_hud, horizontal_scale_of, ocr_roi
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.task_control import TaskStopped
from maapetit.agent.navigation.island_cache import (
    IslandCacheStore, default_calibration, default_overrides, load_player_name,
    map_revision, reviewed_trees, save_player_name, shift_overrides_rects,
)

from maapetit.agent.navigation.map_nameplate import excluded_planet, nameplate
from maapetit.agent.navigation.map_objects import (
    ClassicalVoxelObjectDetector, MapObjectDetector, MapObjectResult, visible_pixels,
    render_diagnostic_overlay,
)
from maapetit.agent.navigation.minimap_bridge import MapBuildProgress
from maapetit.agent.navigation.pose_fusion import (
    locate_player_on_pano_720p, locate_player_on_pano_detailed, reprobe_player_on_map,
)
from maapetit.agent.navigation._panorama_spherical import build_rigid_valid_mask_with_unwarp, clamp_reprobe_grid
from maapetit.agent.navigation._panorama_sweep import format_coverage_summary
from maapetit.agent.navigation.map_zoom import centered, seek_zoom
from maapetit.agent.navigation.map_panorama import ISLAND_2D_CONFIG, IslandPanoramaCache, MAP_ZOOM_OUT_PT, StitchedPanorama, estimate_bg_shift_robust
from maapetit.agent.navigation._scan_cleanup import clean_scan_player
from maapetit.agent.navigation.map_rectify import (
    RectifyConfig, build_island_id, build_player_overlay_mask, build_trapezoid_homography,
    compute_center_dhash, estimate_trapezoid_from_image, mask_player_overlay,
    match_existing_island_id, rectify_map_tile, same_planet_name, slugify_planet_name,
)
from maapetit.agent.navigation.map_session import MapViewSession
from maapetit.agent.navigation.scan_registration import (
    ScanRegistrationError, TreeReviewRequired, adjust_scan_geometry, check_tree_changes, register_scan, remap_tree_marks,
    camera_to_grid, correct_grid_surface, project_objects, reuse_square_grid,
)
from ._island_flat import (
    FlatPhoto, attach_terrain, attach_terrain_from_meta, filter_objects_by_nav_world, prepare_scan_canvas, try_flat_map_source,
)
from ._island_terrain import build_terrain_map
from ._island_photo import detect_objects, save_photo
from maapetit.agent.navigation.motion_calibration import (
    DEFAULT_DEG_PER_MOUSE_PX, DEG_PER_MOUSE_PX_MAX, DEG_PER_MOUSE_PX_MIN, find_open_calibration_corridor,
)
from maapetit.agent.navigation.odometry import StallDetector, scene_motion
from maapetit.agent.navigation.player_locator import (
    PlayerArrowPose, clean_player_name_token, detect_map_player_pose, is_star_sea_island,
)
from maapetit.agent.navigation.weighted_grid import (
    WeightedTraversableGrid, build_weighted_grid_from_panorama,
)
from maapetit.agent.registration import agent_action
from ._island_calibration import ZOOM_CLICK_POST_DELAY, preserve_calibration_if_fallback, wait_zoom_settle

PLANET_NAME_ROI: tuple[int, int, int, int] = (20, 14, 240, 68)
_SCAN_MAX_ESCAPES = 3
_PLANET_NAME_STOPWORDS: tuple[str, ...] = ("区域负荷", "区域", "负荷", "地图", "返回", "友邻", "设施", "房屋")


@dataclass(frozen=True)
class IslandMapTaskResult:
    """建图/更新任务的结构化执行结果（便于日志汇总与离线单测断言）。"""

    succeeded: bool
    island_id: str = ""
    planet_name: str = ""
    tree_count: int = 0
    fruit_count: int = 0
    plain_count: int = 0
    building_count: int = 0
    calibrated: bool = False
    diagnostic_path: str = ""
    reason: str = ""


def _parse_bool(val: Any, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, (bool, int, float)):
        return bool(val)
    text = str(val).strip().lower()
    return True if text in {"1", "true", "yes", "on"} else (False if text in {"0", "false", "no", "off"} else default)


def _parse_grid_dim(val: Any, default: int = 4) -> int:
    try:
        return max(2, min(12, int(val)))
    except (TypeError, ValueError):
        return default


def _same_planet_dir(island_id: str, planet_name: str | None) -> bool:
    """目录名的星球前缀是否与本次识别一致；不一致就宁可新建，绝不覆盖别的星球。"""
    want = slugify_planet_name(planet_name)
    if want in ("", "home", "island"):
        return True
    prefix = island_id.rsplit("_", 1)[0] if "_" in island_id else island_id
    return same_planet_name(prefix, planet_name)


def read_planet_name(runtime: Any, map_frame: Frame | None, *, horizontal_scale: float | None = None) -> str:
    """OCR `M` 地图左上角星球名；识别失败回退 `"home"`。"""
    ocr_fn = getattr(runtime, "ocr", None)
    if map_frame is None or not callable(ocr_fn):
        return "home"
    # ROI 锚定交给 Runtime.ocr；显式 horizontal_scale 仅为兼容旧调用签名。
    del horizontal_scale
    try:
        # 传参考 ROI + HUD 锚，让 Runtime 只做一次 hud_roi 映射；手动映射后再走 auto 会二次偏移。
        hits = ocr_roi(
            ocr_fn, roi=PLANET_NAME_ROI, frame=map_frame, anchor="hud",
        ) or ()
    except (TaskStopped, GameWindowClosed):
        raise
    except Exception:
        return "home"
    for hit in hits:
        text = "".join(str(getattr(hit, "text", hit) or "").split())
        if len(text) >= 2 and not any(sw in text for sw in _PLANET_NAME_STOPWORDS):
            return text[:24]
    return "home"


def _clean_player_name_token(raw: str, *, planet_name: str | None = None) -> str:
    """委托 `player_locator.clean_player_name_token` 统一过滤空白/标点/纯数字/单字符噪声/停用词。"""
    return clean_player_name_token(raw, planet_name=planet_name)


def _read_self_name(runtime: Any, frame: Frame, pose: PlayerArrowPose | None) -> str:
    """读取玩家头顶昵称并严格过滤低置信度（`< 0.60`）/单字符/纯数字 OCR 噪声。"""
    ocr_fn = getattr(runtime, "ocr", None)
    if pose is None or not callable(ocr_fn) or not centered(pose.foot_xy, horizontal_scale_of(runtime)):
        return ""
    try:
        # pose.name_roi 已是压缩帧坐标，world 锚避免默认 auto 并集把识别框扩宽。
        hits = ocr_roi(ocr_fn, roi=pose.name_roi, frame=frame, anchor="world") or ()
    except (TaskStopped, GameWindowClosed):
        raise
    except Exception:
        return ""
    valid_parts: list[str] = []
    for h in hits:
        score = getattr(h, "score", None)
        if isinstance(score, (int, float)) and not isinstance(score, bool) and float(score) < 0.60:
            continue
        tok = _clean_player_name_token(str(getattr(h, "text", h) or ""))
        if tok:
            valid_parts.append(tok)
    joined = "".join(valid_parts)[:16]
    return _clean_player_name_token(joined)


def _zoom_out_to_min(runtime: Any, initial_frame: Frame, session: MapViewSession) -> Frame | None:
    click_fn = getattr(runtime, "click", None)
    if not callable(click_fn) and not callable(getattr(runtime, "click_hud", None)):
        return initial_frame
    for _ in range(2):
        if runtime.stopped:
            return None
        click_hud(runtime, MAP_ZOOM_OUT_PT[0], MAP_ZOOM_OUT_PT[1], post_delay=ZOOM_CLICK_POST_DELAY)
    nxt = wait_zoom_settle(runtime)
    return nxt if (nxt is not None and session.is_visible(nxt, runtime=runtime)) else initial_frame


def _scan_open_failure(runtime: Any, session: MapViewSession) -> IslandMapTaskResult:
    if runtime.stopped:
        return IslandMapTaskResult(False, reason="interrupted")
    if session.last_status == "entry_failed":
        runtime.log("未能返回游戏主界面或确认 M 地图，停止建图并保留原地图。")
        return IslandMapTaskResult(False, reason="map_entry_failed")
    if is_star_sea_island(runtime.capture(), horizontal_scale=horizontal_scale_of(runtime)):
        runtime.log("当前位于星海航行岛，暂不支持建图（仅支持家园岛/好友岛）。")
        return IslandMapTaskResult(False, reason="star_sea_unsupported")
    runtime.log("未能打开 M 大地图，停止建图并保留原地图。")
    return IslandMapTaskResult(False, reason="map_open_failed")


def _scan_views(
    runtime: Any, session: MapViewSession, initial: Frame, cache: IslandPanoramaCache,
) -> tuple[Frame, Frame] | None:
    """Keep the wide island identity thumbnail separate from the full-zoom tiles."""
    def visible(frame: Frame) -> bool:
        return session.is_visible(frame, runtime=runtime)

    wide = seek_zoom(runtime, initial, "min", visible)
    if wide is not None:
        thumbnail = cache.crop_map_strip(wide).copy()
        detail = seek_zoom(runtime, wide, "max", visible)
        if detail is not None:
            runtime.log("已确认最大倍率，开始采集高清地图。")
            return thumbnail, detail
    if not runtime.stopped:
        target = "最小" if wide is None else "最大"
        runtime.log(f"未能确认地图{target}倍率和稳定画面，停止建图并保留原地图。")
    return None


def _player_mask_for_strip(strip_bgr: Frame) -> Frame | None:
    pose = detect_map_player_pose(strip_bgr, apply_ui_mask=False)
    return None if pose is None else build_player_overlay_mask(strip_bgr, pose, pad_px=4)


def _clean_residual_player(pano_bgr: Frame, *, scan_scale: float | None = None) -> Frame:
    """若单帧区域无重叠瓦片覆盖导致玩家三角残留，用 inpaint 清理供物体检测。"""
    if scan_scale is not None:
        return clean_scan_player(pano_bgr, scan_scale)
    pose = detect_map_player_pose(pano_bgr, apply_ui_mask=False)
    return pano_bgr if pose is None else mask_player_overlay(pano_bgr, pose, pad_px=4)


def _locate_player_on_pano(
    pano_cache: IslandPanoramaCache, frame: Frame, h_rect: Frame,
    *, ocr_fn: Any = None, self_name: str | None = None,
) -> tuple[tuple[float, float], float] | None:
    """委托 `pose_fusion.locate_player_on_pano_720p` 在 1280×720 全画幅定位并映射至全景。"""
    hit = locate_player_on_pano_720p(pano_cache, frame, h_rect, ocr_fn=ocr_fn, self_name=self_name, min_conf=0.38)
    return None if hit is None else (hit[0], hit[1])


def find_longest_open_direction(
    grid: WeightedTraversableGrid, start_xy: tuple[float, float],
    *, min_dist_px: float | None = None, step_px: float = 3.0, max_dist_px: float = 160.0,
    avoid_points: Any = (),
) -> tuple[float, float] | None:
    """沿 16 个罗盘方向挑选无障碍直道；优先 `±2` 格纯平低代价格，无结果时回退 `±1` 格兼容窄通道。"""
    min_req = float(grid.resolution_px * 4) if min_dist_px is None else float(min_dist_px)
    wide = find_open_calibration_corridor(
        grid, start_xy, min_dist_px=min_req, max_dist_px=max_dist_px, clearance_cells=2,
        max_cell_cost=1.25, require_flat=True, step_px=step_px, avoid_points=avoid_points,
    )
    if wide is not None:
        return wide
    return find_open_calibration_corridor(
        grid, start_xy, min_dist_px=min_req, max_dist_px=max_dist_px, clearance_cells=1,
        max_cell_cost=float("inf"), require_flat=False, step_px=step_px, avoid_points=avoid_points,
    )


def _angle_diff_deg(a: float, b: float) -> float:
    return ((float(b) - float(a) + 180.0) % 360.0) - 180.0


def _walk_with_stall_guard(
    runtime: Any, motion_driver: Any, duration_s: float, sd: StallDetector,
) -> tuple[float, bool]:
    """按住前进并周期喂帧给 `StallDetector`，返回 `(elapsed_s, stalled)`。"""
    prev_fr = runtime.capture()
    sd.reset(frame=prev_fr, now=0.0, reset_ticks=True)
    elapsed, stalled = 0.0, False
    motion_driver.move(1.0, 0.0)
    try:
        while elapsed < float(duration_s) and not runtime.stopped:
            dt = min(0.25, float(duration_s) - elapsed)
            runtime.sleep(dt)
            elapsed += dt
            cur_fr = runtime.capture()
            if sd.record(scene_motion(prev_fr, cur_fr)):
                stalled = True
                break
            prev_fr = cur_fr
    finally:
        motion_driver.move(0.0, 0.0)
    return (elapsed, stalled)


def _unpack_probe_pose(
    raw: tuple[tuple[float, float], float] | tuple[tuple[float, float], float, bool],
) -> tuple[tuple[float, float], float, bool]:
    """兼容旧 2 元组 `(xy, yaw)`（视作 `yaw_known=True`）与新 3 元组 `(xy, yaw, yaw_known)`。"""
    if len(raw) >= 3:
        return (raw[0], float(raw[1]), bool(raw[2]))
    return (raw[0], float(raw[1]), True)


def _probe_pano_pose(
    map_session: MapViewSession, runtime: Any, pano_cache: IslandPanoramaCache,
    h_rect: Frame, self_name: str, *, planet_name: str | None = None,
    predicted_xy: tuple[float, float] | None = None, grid_rows: int = 4, grid_cols: int = 4,
) -> tuple[tuple[float, float], float, bool] | None:
    if pano_cache.uses_max_zoom or callable(getattr(runtime, "swipe", None)):
        eff_r, eff_c, _ = pano_cache.reprobe_profile(grid_rows, grid_cols)
        anc = reprobe_player_on_map(
            runtime, pano_cache, h_rect, predicted_xy=predicted_xy, self_name=self_name or None,
            planet_name=planet_name, grid_rows=eff_r, grid_cols=eff_c, map_session=map_session,
        )
        return None if anc is None else ((anc.x, anc.y), anc.yaw_deg, bool(anc.yaw_known))
    with map_session.open(runtime) as mframe:
        if mframe is None:
            return None
        zoomed = _zoom_out_to_min(runtime, mframe, map_session)
        if zoomed is None:
            return None
        det = locate_player_on_pano_detailed(
            pano_cache, zoomed, h_rect, ocr_fn=getattr(runtime, "ocr", None),
            self_name=self_name or None, planet_name=planet_name, min_conf=0.38,
        )
        return None if (det is None or det.pano_xy is None) else (det.pano_xy, det.yaw_deg, bool(det.yaw_known))


def _build_rigid_valid_mask(pano_bgr: Frame, meta: dict[str, Any] | None) -> MaskBool | None:
    """`rigid_3dof` 旋转/球面展平全景剔除外围纯黑未覆盖与 remap 楔形区并内缩 2px。"""
    return build_rigid_valid_mask_with_unwarp(pano_bgr, meta)


def run_safe_auto_calibration(
    runtime: Any, pano_cache: IslandPanoramaCache, grid: WeightedTraversableGrid,
    start_pose_pano: tuple[tuple[float, float], float] | tuple[tuple[float, float], float, bool] | None,
    h_rect: Frame, *, map_session: MapViewSession, motion_driver: Any | None = None,
    self_name: str = "", planet_name: str | None = None, start_yaw_known: bool | None = None,
    grid_rows: int = 4, grid_cols: int = 4, walk_sec: float = 1.2, turn_mouse_dx: int = 360,
    turn_walk_sec: float = 0.40, stall_detector: StallDetector | None = None,
    base_calibration: dict[str, Any] | None = None, avoid_points: Any = (),
) -> dict[str, Any]:
    """两段式安全自动标定：先直行测 `v_walk` 并对齐角色/相机角 `mid_yaw`，再大角度转镜+短步测 `deg_per_mouse_px`。"""
    cal = default_calibration()
    if base_calibration:
        cal.update(base_calibration)
    if self_name:
        cal["self_player_name"] = self_name

    def _fallback(reason: str = "") -> dict[str, Any]:
        cal["calibrated"] = False
        cal["source"] = "default"
        if reason:
            cal["fallback_reason"] = reason
        return cal

    if start_pose_pano is None or motion_driver is None or runtime.stopped:
        return _fallback()
    start_xy, start_yaw, inferred_yk = _unpack_probe_pose(start_pose_pano)
    s_yk = inferred_yk if start_yaw_known is None else bool(start_yaw_known)
    open_dir = find_longest_open_direction(grid, start_xy, avoid_points=avoid_points)
    if open_dir is None:
        return _fallback("no_open_los")

    # 起点航向未知（占位 0°）时跳过盲目转镜，直接短走测 v_walk 避免反向撞墙。
    align_dx = (
        int(round(_angle_diff_deg(start_yaw, open_dir[0]) / max(0.05, float(cal.get("deg_per_mouse_px", DEFAULT_DEG_PER_MOUSE_PX)))))
        if s_yk else 0
    )
    sd = stall_detector if stall_detector is not None else StallDetector(min_dt=0.20, threshold=1.5, max_ticks=2)
    try:
        if abs(align_dx) >= 4:
            motion_driver.turn(align_dx, 0)
            runtime.sleep(0.10)
        elapsed_1, stalled_1 = _walk_with_stall_guard(runtime, motion_driver, walk_sec, sd)
    finally:
        motion_driver.release_all()

    if stalled_1 or runtime.stopped or elapsed_1 < 0.35:
        return _fallback("stall_detected" if stalled_1 else "interrupted")

    mid_raw = _probe_pano_pose(
        map_session, runtime, pano_cache, h_rect, self_name,
        planet_name=planet_name, predicted_xy=start_xy, grid_rows=grid_rows, grid_cols=grid_cols,
    )
    if mid_raw is None:
        return _fallback("end_pose_lost")
    mid_xy, mid_yaw, mid_yk = _unpack_probe_pose(mid_raw)
    dist_1 = math.hypot(mid_xy[0] - start_xy[0], mid_xy[1] - start_xy[1])
    v_walk = dist_1 / max(0.35, elapsed_1)
    # 要求直线位移 >= 8px 且速度 >= 8.0 px/s，防止 ~4px 定位抖动/卡滞被误标成极慢速（如实机 3.365）。
    if dist_1 < 8.0 or not (8.0 <= v_walk <= 180.0):
        return _fallback("speed_out_of_range")
    # sprint/walk = 1.4186；旧的 1.55 高估 9.3%。
    cal["v_walk_px_s"], cal["v_sprint_px_s"] = round(v_walk, 3), round(v_walk * 1.4186, 3)

    # 第二段：优先用 start->mid 与 mid->end 真实位移夹角（抗橙三角锯齿），短步回退橙三角并限幅 [0.08, 0.45]。
    tdx = int(turn_mouse_dx)
    if mid_yk and abs(tdx) >= 20 and float(turn_walk_sec) > 0.0 and not runtime.stopped:
        try:
            motion_driver.turn(tdx, 0)
            runtime.sleep(0.10)
            elapsed_2, stalled_2 = _walk_with_stall_guard(runtime, motion_driver, turn_walk_sec, sd)
        finally:
            motion_driver.release_all()
        if not stalled_2 and not runtime.stopped and elapsed_2 >= 0.15:
            end_raw = _probe_pano_pose(
                map_session, runtime, pano_cache, h_rect, self_name,
                planet_name=planet_name, predicted_xy=mid_xy, grid_rows=grid_rows, grid_cols=grid_cols,
            )
            if end_raw is not None:
                end_xy, end_yaw, end_yk = _unpack_probe_pose(end_raw)
                dist_2 = math.hypot(end_xy[0] - mid_xy[0], end_xy[1] - mid_xy[1])
                if dist_1 >= 18.0 and dist_2 >= 18.0:
                    b1 = math.degrees(math.atan2(mid_xy[0] - start_xy[0], -(mid_xy[1] - start_xy[1]))) % 360.0
                    b2 = math.degrees(math.atan2(end_xy[0] - mid_xy[0], -(end_xy[1] - mid_xy[1]))) % 360.0
                    signed_dyaw = _angle_diff_deg(b1, b2)
                else:
                    signed_dyaw = _angle_diff_deg(mid_yaw, end_yaw) if end_yk else 0.0
                if signed_dyaw * float(tdx) > 0.0 and abs(signed_dyaw) >= 4.0:
                    est_deg = abs(signed_dyaw) / float(abs(tdx))
                    if DEG_PER_MOUSE_PX_MIN <= est_deg <= DEG_PER_MOUSE_PX_MAX:
                        cal["deg_per_mouse_px"] = round(est_deg, 5)
    cal["calibrated"], cal["source"] = True, "auto_los"
    cal.pop("fallback_reason", None)
    return cal


def _align_panorama_shift(old_pano: Frame, new_pano: Frame) -> tuple[bool, float, float, float]:
    """估计 `new_pano` 相对 `old_pano` 的背景平移 `(ok, dx, dy, conf)`，兼容两图尺寸不等。"""
    oh, ow = old_pano.shape[:2]
    nh, nw = new_pano.shape[:2]
    if (oh, ow) == (nh, nw):
        return estimate_bg_shift_robust(old_pano, new_pano)
    ch, cw = min(oh, nh), min(ow, nw)
    if min(ch, cw) >= 48:
        ok, dx, dy, conf = estimate_bg_shift_robust(old_pano[:ch, :cw], new_pano[:ch, :cw])
        if ok:
            return (True, dx, dy, conf)
    og = cv2.cvtColor(old_pano, cv2.COLOR_BGR2GRAY) if old_pano.ndim == 3 else old_pano
    ng = cv2.cvtColor(new_pano, cv2.COLOR_BGR2GRAY) if new_pano.ndim == 3 else new_pano
    th, tw = max(24, min(int(oh * 0.55), nh - 2)), max(24, min(int(ow * 0.55), nw - 2))
    if th >= nh or tw >= nw or float(np.std(og)) < 2.0 or float(np.std(ng)) < 2.0:
        return (False, 0.0, 0.0, 0.0)
    ox0, oy0 = (ow - tw) // 2, (oh - th) // 2
    res = cv2.matchTemplate(ng, og[oy0 : oy0 + th, ox0 : ox0 + tw], cv2.TM_CCOEFF_NORMED)
    _, mv, _, ml = cv2.minMaxLoc(res)
    if not math.isfinite(float(mv)) or float(mv) < 0.45:
        return (False, 0.0, 0.0, max(0.0, float(mv)) if math.isfinite(float(mv)) else 0.0)
    return (True, float(ml[0] - ox0), float(ml[1] - oy0), float(mv))


def _export_scan_tiles(runtime: Any, directory: Path, cache: IslandPanoramaCache, meta: dict[str, Any]) -> None:
    tiles = cache.last_raw_tiles
    if not tiles:
        return
    rejected = int(meta.get("rejected_count") or 0)
    if rejected:
        why = f"丢弃 {rejected} 块"
    elif (meta.get("stitch_quality") or {}).get("south_extension_px"):
        why = "南侧补采"
    elif any(float(v or 0.) >= .20 for v in (meta.get("border_land_ratios") or {}).values()):
        why = "边沿仍有未见海陆地"
    elif cache.retained_strips(tiles) is not None:
        why = "高清扫图"
    else:
        return
    dumped = _dump_debug_tiles(directory / "debug_tiles", tiles, cache=cache)
    if dumped:
        runtime.log(f"自动导出原始瓦片供排查（{why}）：{dumped}", detail=True)


def _dump_debug_tiles(
    target_dir: Path, tiles: list[Frame], *, max_tiles: int = 480, cache: IslandPanoramaCache | None = None,
) -> str:
    """Redact full frames once. The sweep owns the provenance of retained strips."""
    if not tiles:
        return ""
    tails = cache.retained_strips(tiles) if cache else None
    try:
        if target_dir.parent.name.startswith("_failed_"):
            # Each failed capture is independent evidence, including a
            # partial row. Never remove an earlier failure during export.
            target_dir = target_dir.parent / _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f") / target_dir.name
        elif target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=False)
        hashes = {}
        for idx, tile in enumerate(tiles[:max(1, max_tiles)]):
            if tile is None or not getattr(tile, "size", 0):
                continue
            dst = save_image(target_dir / f"tile_{idx:02d}.png", tile, full_frame=tails is None)
            hashes[dst.name] = hashlib.sha256(dst.read_bytes()).hexdigest()
            if tails and idx in tails:
                dst = save_image(target_dir / f"south_{idx:02d}.png", tails[idx], full_frame=False)
                hashes[dst.name] = hashlib.sha256(dst.read_bytes()).hexdigest()
        meta = cache.scan_manifest() if cache else {}
        write_json(target_dir / "manifest.json", {
            "sha256": hashes, "quality": meta.get("stitch_quality"), "rect": meta.get("H_rect"),
            "viewport": meta.get("viewport_roi"), "scale": meta.get("scale"),
            "horizontal_scale": meta.get("capture_horizontal_scale", 1.),
            **({"failed_scan": meta["failed_scan"]} if "failed_scan" in meta else {}),
        })
        return str(target_dir)
    except (OSError, ValueError, cv2.error):
        return ""


def _scan_rejected(
    runtime: Any, store: IslandCacheStore, island_id: str, planet_name: str, reason: str | ScanRegistrationError,
    cache: IslandPanoramaCache | None, preview: Frame,
) -> IslandMapTaskResult:
    review = reason if isinstance(reason, TreeReviewRequired) else None
    reason = str(reason)
    detail = {
        "ShorelineMismatch": "扫描图与游戏地形的海岸或码头未能可靠对齐",
        "GridAlignmentConflict": "多处地标与同岛区域负荷网格存在一致错位，已保留原图",
        "GridAlignmentUnavailable": "区域负荷网格未能与地形可靠对齐，请确认网格清晰可见或改用高清扫描",
        "WorldGridChanged": "新旧地形网格不一致",
        "ShorelineClipped": "裁边后海滩覆盖不完整",
        "CoastClipped": "裁切后海滩或赶海区域超出显示范围",
        "ScanAlignmentLost": "新图未能匹配原地图的地形",
        "TerrainUnavailable": "未能加载地形高程",
        "CacheAccessRequired": "未获准读取游戏地形缓存，可在「岛屿地图 → 建图设置」中选择",
        "PreviousAlignmentUnavailable": "旧图含有个人标记，无法可靠换算其位置",
        "MarkerOutsideMap": "个人标记超出新地图范围",
        "CopyFailed": "无法保存待复核地图副本，原图已保留",
        "MapChanged": "建图期间原地图或标记已更改，取消发布副本",
    }.get(reason, "无法确认新旧地图的坐标关系")
    if review:
        preview = review.preview
        runtime.log(f"树标从 {review.before} 棵减少到 {review.after} 棵，已保留原地图与标记。"
                    "预览中红叉表示消失，蓝圈表示新增。可在「岛屿地图 → 树木复核」标记后用本次扫描重新识别为副本。")
    else:
        runtime.log(f"{detail}（{reason}），已取消保存并保留原地图与标记。请检查游戏缓存和扫描范围。")
    try:
        store.update_scan_preview(preview)
        runtime.log("已保留待核对扫描，可从「岛屿地图」打开只读预览。该预览无法用于导航。")
    except (OSError, ValueError, cv2.error) as exc:
        runtime.log(f"未能写入扫描预览：{exc}")
    if cache and cache.last_raw_tiles:
        dumped = _dump_debug_tiles(store.root / f"_failed_{island_id}" / "debug_tiles", cache.last_raw_tiles, cache=cache)
        if dumped:
            runtime.log(f"已导出失败原始瓦片供排查：{dumped}")
    return IslandMapTaskResult(False, island_id, planet_name, reason=reason)


def _sweep_2d_rectified(
    pano_cache: IslandPanoramaCache, runtime: Any, center_frame: Frame, session: MapViewSession,
    h_rect: Frame, rows: int, cols: int, *, rigid_mode: bool = True, auto_expand: bool = True,
    settings: ScanSettings = ScanSettings(), progress: MapBuildProgress | None = None,
) -> bool:
    is_eye = bool(np.allclose(np.asarray(h_rect, dtype=np.float64), np.eye(3), atol=1e-5))
    geometry = settings.capture_plan(getattr(runtime, "frame_viewport", None))
    width, height = geometry["step"]
    if rigid_mode and auto_expand:
        cols = max(cols, settings.coverage_columns(width))
        runtime.log(f"按实际步长校验东岸覆盖，每行计划至少 {cols} 列，触及物理边界提前折返。")
    runtime.log(f"高清扫图 {settings.preset}，原始分辨率 {geometry['native'] or '未知'}，"
                f"采集 {geometry['capture'] or '未知'}，720p 等效步长 {width} × {height} px，"
                f"控制拖动 {geometry['gesture']}，设备等效 {geometry['native_step'] or '未知'}，"
                f"停稳等待 {geometry['settle']} ms。")
    ok = pano_cache.build_2d_grid_from_open_map(
        runtime, center_frame, rows=rows, cols=cols, anchor_nw=True,
        is_map_visible_fn=lambda fr: session.is_visible(fr, runtime=runtime), normalize_zoom=False,
        tile_preprocessor=None if is_eye or rigid_mode else (lambda s: rectify_map_tile(s, h_rect)),
        player_mask_fn=_player_mask_for_strip, rigid_mode=bool(rigid_mode),
        auto_expand=bool(auto_expand), max_expand_rows=30, max_expand_cols=16, plane_rect=h_rect if rigid_mode else None,
        max_zoom=True, h_swipe_px=width, v_swipe_px=height, settle_ms=geometry["settle"], capture_plan=geometry, observer=progress,
    )
    if ok and pano_cache.ready and not pano_cache.is_collapsed():
        return True
    raw, used, summary = pano_cache.stitch_diagnostics()
    if used:
        runtime.log(f"全景拼接失败：采集 {raw} 块仅成功挂接 {used} 块（拒绝原因：{summary}），未覆盖旧缓存。")
    else:
        runtime.log(f"高清扫图中止，已采集 {raw} 张。原因：{summary}。已保留原地图。")
    return False


# 自动扫描按原片约 16 px/格保存。放大到两倍只增加插值像素，
# 并使高差反投影超过 4096 边长上限。已有 32 px/格的底图保留原尺度。
RECT_CELL_PX = 16


def _grid_line_exclusion(pano_w: int, pano_h: int, grid: Any, cell_px: int) -> U8Array:
    """拉正图上「区块边界 + 绿色网格线」的掩膜，建栅格时用作排除区。

    不排除的话，绿色网格线会在加权栅格里被当成可走地形，寻路会沿网格线跑；
    区块边界本身还会把 0.6 m 的格子劈成两半。
    """
    mask = np.full((pano_h, pano_w), 255, dtype=np.uint8)
    border = max(2, cell_px // 8)
    chunk_px = int(grid.chunk_size) * int(cell_px)
    for k in range(grid.chunks_x + 1):
        x = k * chunk_px
        mask[:, max(0, x - border):min(pano_w, x + border)] = 0
    for k in range(grid.chunks_y + 1):
        y = k * chunk_px
        mask[max(0, y - border):min(pano_h, y + border), :] = 0
    return mask


# 整岛 world grid 是 13×9 chunk；超过这个量级说明网格检测被纹理骗了。
MAX_PANO_CHUNKS_X = 20
MAX_PANO_CHUNKS_Y = 16
PANO_MAX_DIM = 4096


def _rectify_pano_by_chunk_grid(
    runtime: Any, pano: Frame, resolution_px: int, *,
    valid_mask: Frame | None = None,
    cache_world: Any = None,
) -> tuple[Frame, Frame | None, dict[str, Any] | None]:
    """裁黑边 → 检测 16×16 区块网格（有游戏缓存时逐区块/逐格锁定全岛范围，含北部扩建区块）→ 分段线性拉正 → 填黑块。"""
    from maapetit.agent.navigation.flat_map import detect_chunk_grid, rectify_to_square_chunks, valid_world_score
    from ._island_flat import _repair_black_holes

    grid = detect_chunk_grid(pano)
    if grid is None:
        runtime.log("未检测到 16×16 区域加载网格，跳过区块拉正。")
        return pano, None, None
    if grid.chunks_x > MAX_PANO_CHUNKS_X or grid.chunks_y > MAX_PANO_CHUNKS_Y:
        runtime.log(
            f"[警告] 区块网格异常（{grid.chunks_x}×{grid.chunks_y} chunk），"
            f"跳过拉正并保留原始拼接图。"
        )
        return pano, None, None

    metrics = {}
    if cache_world is not None:
        try:
            from maapetit.agent.navigation.game_cache_map import align_chunk_grid_to_world
            aligned_grid, (res_dc, res_dr), align_score = align_chunk_grid_to_world(
                pano, grid, cache_world, valid_mask=valid_mask,
            )
            if valid_world_score(align_score):
                grid = aligned_grid
                metrics = {"world_score": float(align_score), "contrast_offset": [int(res_dc), int(res_dr)]}
                wg_c = cache_world.grid
                runtime.log(
                    f"区块与游戏缓存逐格对齐：{grid.chunks_x}×{grid.chunks_y} 区块 = {grid.cells_x}×{grid.cells_y} 格"
                    f"（gx={wg_c.gx_min}..{wg_c.gx_min + wg_c.width}, gz={wg_c.gz_min}..{wg_c.gz_min + wg_c.height}，"
                    f"局部对比峰=({res_dc:+d},{res_dr:+d}) 格，未平移，匹配分={align_score:.3f}）"
                )
        except (TaskStopped, GameWindowClosed):
            raise
        except Exception as exc:
            runtime.log(f"[警告] 区块与游戏缓存对齐失败（{exc}）。")
        if not metrics:
            raise ScanRegistrationError("GridAlignmentUnavailable")

    rect, valid = rectify_to_square_chunks(pano, grid, cell_px=int(resolution_px), valid_mask=valid_mask)
    rect, holes = _repair_black_holes(rect)
    if holes:
        runtime.log(f"已填补 {holes} 个未覆盖像素。")
    # 已与游戏缓存逐格 1:1 锁定时，可行走域由 NVDB 精确接管，不因相机边缘视口止点误封北端/南端海角。
    out_valid = None if metrics else valid
    runtime.log(
        f"区块网格已拉正：{grid.chunks_x}×{grid.chunks_y} 区块 = {grid.cells_x}×{grid.cells_y} 格，"
        f"{pano.shape[1]}×{pano.shape[0]} px → {rect.shape[1]}×{rect.shape[0]} px"
        f"（区块 {grid.chunk_width_px:.1f}×{grid.chunk_height_px:.1f} px）"
    )
    return rect, out_valid, {**grid.to_dict(), **metrics}


def _probe_game_cache_world(
    runtime: Any, access: CacheAccess, meta: dict[str, Any], root: Path | str | None, snapshot: str = "",
    *, fresh_scan: bool = False, selected: CacheSnapshot | None = None,
) -> tuple[Any, Any]:
    """探测并加载完整范围（含北部扩建区块）的本地 BTID/NVDB 游戏缓存，同时把元数据写入 `meta`。"""
    if access.status() != "allowed":
        runtime.log("未获准读取游戏地形缓存。可在「岛屿地图 → 建图设置」中更改。")
        return None, None
    try:
        from maapetit.agent.navigation.game_cache_map import world_grid_meta
        if fresh_scan:
            if selected is None:
                return None, None
            selected.verify()
        else:
            binding = meta.get("game_cache") or {}
            recorded = binding.get("snapshot") if binding.get("snapshot_version") == 2 else ""
            selected = access.select(root, snapshot or (recorded if isinstance(recorded, str) else ""))
        chosen = selected.cache
        assert chosen.nav_path is not None
        target_wg = selected.bound_grid(meta, legacy_choice=bool(snapshot), fresh_scan=fresh_scan)
        world = chosen.to_world_grid(grid=target_wg, samples=4, include_clearance=True)
        selected.verify()
        wg_dict = world_grid_meta(world.grid)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        runtime.log(f"[警告] 读取游戏缓存高程失败（{exc}），本次建图将没有高程数据。")
        return None, None
    meta["game_cache"] = {
        "root": str(chosen.root), "uid": chosen.uid, "scene": chosen.scene, "map_id": chosen.map_id,
        **selected.versions(), "layers": sorted(world.layers),
    }
    meta["world_grid"] = wg_dict
    runtime.log(
        f"已加载完整游戏缓存：{chosen.prefix}（navmesh={chosen.nav_path.name}，"
        f"gx={wg_dict['gx_min']}..{wg_dict['gx_min'] + wg_dict['width']}, "
        f"gz={wg_dict['gz_min']}..{wg_dict['gz_min'] + wg_dict['height']}，"
        f"{wg_dict['width']}×{wg_dict['height']} 格 @ {wg_dict['meters_per_cell']} m）"
    )
    return selected, world


@dataclass(frozen=True)
class _TreeReview:
    revision: str
    edits: int
    before: int
    lost: int
    preview: Frame | None
    source_cell: int = 0


@dataclass(frozen=True)
class _IslandScan:
    image: Frame
    objects: MapObjectResult
    grid: WeightedTraversableGrid
    overrides: dict[str, Any]
    meta: dict[str, Any]
    review: _TreeReview | None = None
    expected: tuple[str, int] | None = None

    def copy_calibration(self, store: IslandCacheStore, origin: str) -> dict[str, Any]:
        calibration = store.load_calibration(origin)
        if self.review and self.review.source_cell:
            # Map pixels per second change with density. Angles per mouse
            # pixel and other machine settings are independent of the map.
            cell = self.grid.resolution_px
            for key in ("v_walk_px_s", "v_sprint_px_s", "v_slow_walk_px_s"):
                value = calibration.get(key)
                if isinstance(value, (int, float)) and math.isfinite(value):
                    calibration[key] = value * cell / self.review.source_cell
            meters = self.meta["world_grid"]["meters_per_cell"]
            calibration.update(cell_meters=meters, meters_per_pixel=meters / cell)
        return calibration

    def can_publish_review(self) -> bool:
        """Each capture mode must establish its own registration before publishing a copy."""
        if self.grid.terrain is None or not np.isfinite(self.grid.cost).any():
            return False
        if self.meta.get("stitch_mode") != "flat_wasd_rows":
            camera = self.meta.get("scan_alignment")
            coverage: object = camera.get("beach_coverage") if isinstance(camera, dict) else None
            return isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and .99 <= coverage <= 1.
        from maapetit.agent.navigation.flat_map import ChunkGrid
        h, w = self.image.shape[:2]
        chunks = ChunkGrid.from_canvas(self.meta, w, h)
        return bool(chunks and self.meta.get("flat_rectified") and chunks.registered(self.meta)
                    and self.grid.shape == (chunks.cells_y, chunks.cells_x)
                    and self.grid.resolution_px == self.meta.get("tile_px"))


def _assemble_island_scan(
    runtime: Any, *, store: IslandCacheStore, island_id: str, source: StitchedPanorama,
    detector: MapObjectDetector, resolution_px: int, cache_world: Any, chosen_cache: Any,
    rect_cfg: RectifyConfig, h_rect: Frame, preserve: bool, match_radius_px: float = 18.0,
    allow_tree_loss: bool = False, progress: MapBuildProgress | None = None, cache_jumps: bool = True,
) -> _IslandScan:
    """检测在原生扫描分辨率进行。树木、标记、导航栅格和定位统一在最终底图坐标系发布。"""
    meta = source.metadata
    planar = meta.get("stitch_mode") == "planar_grid"
    expected = store.revisions(island_id)
    old_meta = store.load_meta(island_id) or {}
    switching = switched_mode(old_meta, meta)
    if incompatible(old_meta, meta):
        raise ScanRegistrationError("WorldGridChanged")
    if switching:
        if (not same_world(old_meta, meta) or not terrain_stamp(old_meta)
                or not (old_meta.get("scan_alignment") if not planar else old_meta.get("flat_rectified"))):
            raise ScanRegistrationError("WorldGridChanged")
    elif not preserve:
        old_meta = {}
    image = _clean_residual_player(source.image, scan_scale=meta["scale"] if planar else None)
    image, valid_mask = prepare_scan_canvas(
        image, meta, runtime.log, valid_mask=source.valid_mask, max_dim=PANO_MAX_DIM,
    )
    if planar:
        # 最大倍率按海滩在整岛范围配准，局部围栏、地砖等直线不能作为区块网格再次拉伸。
        chunks, chunk_valid = None, None
    else:
        grid_source_size = [image.shape[1], image.shape[0]]
        grid_cell = 32 if old_meta.get("flat_rectified") and old_meta.get("tile_px") == 32 else RECT_CELL_PX
        image, chunk_valid, chunks = _rectify_pano_by_chunk_grid(
            runtime, image, grid_cell, valid_mask=valid_mask, cache_world=cache_world,
        )
        if chunks is not None:
            meta["grid_source_size"] = grid_source_size
    if chunks is not None:
        meta.update(chunk_grid=chunks, flat_rectified=True, tile_px=grid_cell)
        h_rect = np.eye(3, dtype=np.float64)
        rect_cfg = RectifyConfig(top_width_ratio=1.0, source="flat_chunk_grid")
        resolution_px = grid_cell
    exact = (cache_world is not None and chunks is not None and "world_score" in chunks and image.shape[:2] ==
             (cache_world.grid.height * resolution_px, cache_world.grid.width * resolution_px))
    if cache_world is not None and meta.get("stitch_mode") == "flat_wasd_rows" and not exact:
        raise ScanRegistrationError("GridAlignmentUnavailable")
    camera_scan = planar or (chunks is None and meta.get("stitch_mode") == "rigid_3dof"
                             and (meta.get("unwarp") or {}).get("model") == "spherical_pinhole_v2")
    if chosen_cache is not None and not (camera_scan or exact):
        raise ScanRegistrationError("GridAlignmentUnavailable")
    valid: MaskBool | None = None
    if not camera_scan and not exact:
        valid = (chunk_valid > 0) if chunk_valid is not None else _build_rigid_valid_mask(image, meta)
    # Keep native pixels until the coordinate transform is proven. Objects
    # are detected once, on exactly one of the native or independent paths.
    native = image
    native_unit = resolution_px
    if progress:
        progress.stage("registration")
    previous = store.load_pano(island_id) if preserve or switching else None
    if switching and previous is None:
        raise ScanRegistrationError("MissingSourceMap")
    original_objects = store.load_objects(island_id) if preserve or switching else None
    old_objects = original_objects if preserve else None
    original_edits = store.load_overrides(island_id) if preserve or switching else default_overrides()
    overrides = original_edits if preserve else default_overrides()
    edits = overrides["revision"]
    review = None
    shift, confidence = (0.0, 0.0), 0.0
    beach = getattr(cache_world, "layers", {}).get("Beach")
    registration = None
    same_grid = False
    if old_meta.get("scan_alignment"):
        bounds = ("gx_min", "gz_min", "width", "height", "meters_per_cell")
        before, now = old_meta.get("world_grid") or {}, meta.get("world_grid") or {}
        if any(before.get(key) != now.get(key) for key in bounds):
            raise ScanRegistrationError("WorldGridChanged")
    height_map = getattr(getattr(cache_world, "nav", None), "height", None)
    if camera_scan:
        if beach is None or chosen_cache is None or height_map is None or height_map.shape != beach.mask.shape:
            raise ScanRegistrationError("TerrainUnavailable")
        south = source.south if planar and image.shape == source.image.shape else None
        registration = register_scan(
            image, MapObjectResult(), beach.mask, previous=previous, previous_meta=old_meta,
            current_meta=meta, old_objects=old_objects, overrides=overrides,
            terrain=height_map if planar else None, log_fn=runtime.log,
            south=south,
        )
        if registration is None:
            raise ScanRegistrationError("ShorelineMismatch")
        if south is not None and (tidal := cache_world.layers.get("SeaCatchingArea")) is not None:
            registration = registration.with_tidal_water(beach.mask, tidal.mask, south)
    if registration is not None:
        image, valid = registration.image, registration.valid
        old_objects, overrides = registration.old_objects, registration.overrides
        tidal = cache_world.layers.get("SeaCatchingArea") if planar else None
        geometry = registration.verified_geometry(
            beach.mask if planar and beach is not None else None, tidal.mask if tidal is not None else None,
        )
        resolution_px, exact = registration.alignment.cell_px, True
        meta["scan_alignment"] = geometry
        if "display_bounds" in geometry:
            runtime.log("已使用南岸多视角原片恢复被裁切的赶海格心，保留未观测区域透明。")
        if planar:
            check = geometry.get("coast", {})
            if "land_iou" in check:
                mode = "南岸和码头辅助" if check["anchor"] == "south_dock" else "海滩环"
                runtime.log(f"{mode}配准，海陆重合 {check['land_iou']:.1%}，码头覆盖 {check['dock_cover']:.1%}，"
                            f"两侧海面 {check['dock_flanks']:.1%}，末端外海面 {check['dock_beyond']:.1%}，"
                            f"已检查 {geometry['tidal_cells']} 个赶海格心。")
        adjust_scan_geometry(meta, np.asarray(geometry["to_map"]))
        if "relief_px" in geometry:
            runtime.log("已根据可见崖顶校正高差，底图、树木和定位共用同一份校正。")
        elif planar:
            runtime.log("可见崖顶不足或高差拟合不一致，仅完成海岸配准。请核对高地的树标与定位。")
        confidence = geometry["beach_iou"]
        runtime.log(f"已校正方向与格距，海滩轮廓重合度 {confidence:.1%}，每格 {resolution_px} 像素。")
    elif (switching and exact and beach is not None and height_map is not None):
        old_objects, overrides = camera_to_grid(
            previous, old_meta, image, meta, beach.mask, height_map, resolution_px, runtime.log, old_objects, overrides,
        )
        same_grid = True
        confidence = meta["chunk_grid"]["world_score"]
    elif old_meta.get("scan_alignment"):
        raise ScanRegistrationError("ScanAlignmentLost")
    elif (exact and previous is not None and beach is not None and height_map is not None
          and reuse_square_grid(previous, old_meta, image, meta, beach.mask, height_map, resolution_px, runtime.log)):
        same_grid = True
        confidence = meta["chunk_grid"]["world_score"]
    elif previous is not None:
        ok, dx, dy, confidence = _align_panorama_shift(previous, image)
        if ok:
            shift = (dx, dy)
            overrides = shift_overrides_rects(overrides, shift)
        elif image.shape[:2] != previous.shape[:2]:
            raise ScanRegistrationError("MapGeometryChanged")
        else:
            runtime.log("底图特征配准置信度不足，保持原坐标，请核对诊断图。")
    if exact:
        if height_map is None:
            raise ScanRegistrationError("TerrainUnavailable")
        # Repeated terraces in a camera scan can line up one storey away.
        # Require the independently measured projection before using local faces.
        allow_local = "relief_px" in meta.get("scan_alignment", {})
        if chunks is not None and meta.get("stitch_mode") == "flat_wasd_rows":
            image, old_objects = correct_grid_surface(
                image, height_map, resolution_px, meta, old_meta if same_grid else {}, old_objects,
            )
            native = image
            allow_local = "grid_relief_px" in meta
            if allow_local:
                runtime.log("已在实测区块网格上校正高差，保存可逆投影供后续定位使用。")
        evidence = terrain_evidence(image, height_map, resolution_px, allow_local)
        partition = "有效崖面" if evidence.get("local") else "全岛"
        runtime.log(f"内陆高差复核，采样 {evidence.get('samples', 0)}，{partition}分布 {evidence.get('regions', 0)}/4，"
                    f"吻合 {evidence.get('support', 0):.1%}，冲突 {evidence.get('conflict', 0):.1%}。")
        if not evidence["confirmed"]:
            raise ScanRegistrationError("TerrainUnconfirmed")
        meta["terrain_evidence"] = evidence
    native_mask = visible_pixels(native) if camera_scan else valid
    optical_scale, optical_cell = float(meta["scale"]), float(native_unit)
    if camera_scan and meta.get("zoom") == "max":
        # 镜头倍率和全景缩放是两个独立量。用全岛跨度估算成像格距，
        # 仅供树冠检测选择采样率，导航仍使用配准后的真实格距。
        columns = getattr(getattr(cache_world, "grid", None), "width", 208)
        optical_cell = native.shape[1] / max(1, columns)
        optical_scale = optical_cell / 10.
    if progress:
        progress.stage("trees")
    objects = detect_objects(source, detector, native, {
        "scale": optical_scale, "tile_px": optical_cell, "unwarp": meta.get("unwarp"), "planar_grid": planar,
        "flat_rectified": chunks is not None, "chunk_grid": chunks,
        **({"valid_mask": native_mask} if native_mask is not None else {}),
    })
    del native, native_mask
    if registration is not None:
        objects = project_objects(objects, registration.alignment)
    if exact:
        objects = filter_objects_by_nav_world(
            objects, cache_world, resolution_px, registered_scan=registration is not None, image=image,
        )
    if old_objects is not None:
        if registration and original_objects and previous is not None and old_meta.get("scan_alignment"):
            # Read templates at the old pixels, search on the new relief surface.
            objects = recheck_registered_trees(
                original_objects, objects, previous, image, cache_world, resolution_px,
                views=source.views, alignment=registration.alignment,
                projected=old_objects, marks=overrides.get("tree_marks"),
            )
            if count := objects.meta.get("multi_view_recovered"):
                runtime.log(f"已用重叠原图交叉复核，补回 {count} 个树标。")
        cell = resolution_px if registration or same_grid else 0
        objects = merge_scan_trees(
            old_objects, objects, overrides, shift=shift,
            radius=max(match_radius_px, cell) if same_grid else match_radius_px, cell=cell,
        )
        if cell:
            if not switching and not allow_tree_loss:
                try:
                    check_tree_changes(
                        replace(old_objects, trees=reviewed_trees(old_objects.trees, overrides)),
                        replace(objects, trees=reviewed_trees(objects.trees, overrides)), image, resolution_px,
                    )
                except TreeReviewRequired as change:
                    # Tree turnover vetoes replacing an island. It cannot certify
                    # or invalidate the new grid, which must still pass terrain checks.
                    if not map_revision(old_meta):
                        raise
                    review = _TreeReview(map_revision(old_meta), edits, change.before, change.lost, change.preview)
            overrides = remap_tree_marks(old_objects, objects, overrides, resolution_px)
    if switching:
        before_ids = {t.id for t in reviewed_trees(original_objects.trees, original_edits)} if original_objects else set()
        active_ids = {t.id for t in reviewed_trees(objects.trees, overrides)}
        review = _TreeReview(*expected, len(before_ids), len(before_ids - active_ids), None, int(old_meta["tile_px"]))
    elif old_meta.get("tree_review_of"):
        meta["tree_review_of"] = old_meta["tree_review_of"]
    px_mult = max(1.0, resolution_px / 10.0)
    if progress:
        progress.stage("terrain")
    grid = build_weighted_grid_from_panorama(
        image, buildings=objects.buildings, trees=reviewed_trees(objects.trees, overrides),
        resolution_px=resolution_px, valid_mask=valid,
        single_tier_px=9.0 * px_mult, max_jump_river_px=26.0 * px_mult,
    )
    if grid.terrain is None:
        if exact and chosen_cache is not None:
            attached = attach_terrain(
                runtime, grid, cache_world, float(cache_world.grid.meters_per_cell),
                store.root / "_terrain_cache" if cache_jumps and review is None else None,
                fuse_exact_cells=True,
                scan_valid=valid if registration else None,
            )
            if not attached:
                raise ScanRegistrationError("TerrainUnavailable")
        elif not (camera_scan or meta.get("stitch_mode") == "flat_wasd_rows"):
            attach_terrain_from_meta(runtime, grid, meta, islands=store.root)
    ph, pw = image.shape[:2]
    meta.update({
        "rectify": rect_cfg.to_dict(), "H_rect": [[round(float(v), 8) for v in row] for row in h_rect.tolist()],
        "pano_w": int(pw), "pano_h": int(ph), "canvas_w": int(pw), "canvas_h": int(ph),
        "tile_px": float(resolution_px), "grid_resolution_px": int(resolution_px),
        "west_x": 0.0, "east_x": float(pw), "north_y": 0.0, "south_y": float(ph),
        "align_shift_xy": [round(shift[0], 2), round(shift[1], 2)], "align_conf": round(float(confidence), 3),
    })
    return _IslandScan(image, _refresh_approach_points(objects, grid), grid, overrides, meta, review, expected)


def _save_review_copy(
    runtime: Any, store: IslandCacheStore, origin: str, planet: str, center: Frame, scan: _IslandScan, *,
    history: ScanHistory, ticket: str, progress: MapBuildProgress, diagnostics: IslandPanoramaCache | None,
    selection: CacheSnapshot | None = None,
) -> IslandMapTaskResult:
    """Publish a complete, separately selectable map only after registration and terrain validation."""
    review = scan.review
    assert review is not None
    if not scan.can_publish_review():
        raise ScanRegistrationError("TerrainUnavailable")
    target = (store.mode_copy_id(origin, scan.meta) if review.source_cell
              else f"{slugify_planet_name(planet)}_{uuid4().hex[:12]}")
    meta = dict(scan.meta, island_id=target, planet_name=planet, center_dhash=compute_center_dhash(center),
                updated_at=_dt.datetime.now().isoformat(timespec="seconds"), tree_review_of=origin,
                tree_review_before=review.before, tree_review_lost=review.lost)
    active = reviewed_trees(scan.objects.trees, scan.overrides)
    calibration = scan.copy_calibration(store, origin)
    progress.stage("saving")
    try:
        with store.stage_copy(origin, target, review.revision, review.edits) as staging:
            staging.publish_map(target, scan.image, center, meta, scan.grid, scan.objects, scan.overrides, calibration)
            if selection:
                selection.verify()
    except (OSError, ValueError, cv2.error) as exc:
        reason = str(exc) if str(exc) in ("MapChanged", "SnapshotChanged", "CacheAccessRequired") else "CopyFailed"
        raise ScanRegistrationError(reason) from exc
    if ticket:
        history.finish(ticket, "readyForReview")
    progress.ready(target, meta, scan.image.shape[1], scan.image.shape[0], active, scan.overrides["revision"])
    runtime.log(f"地形建图完成，已另存地图 {target[-6:]}。原图 {review.before} 棵树，新图 {len(active)} 棵，"
                f"{review.lost} 个旧树标未匹配。请在「岛屿地图」选择新图核对树木，原图与标记已保留。")
    try:
        store.update_scan_preview(review.preview)
    except (OSError, ValueError, cv2.error) as exc:
        runtime.log(f"已另存地图，但无法保存树木差异预览（{exc}）。")
    if diagnostics:
        _export_scan_tiles(runtime, store.island_dir(target), diagnostics, meta)
    fruit = sum(t.species == "fruit" for t in active)
    return IslandMapTaskResult(True, target, planet, len(active), fruit, len(active)-fruit,
                               len(scan.objects.buildings), bool(calibration.get("calibrated")), reason="readyForReview")


def _publication_failed(progress: MapBuildProgress, history: ScanHistory, ticket: str, exc: Exception) -> str:
    reason = str(exc) if str(exc) in ("CacheAccessRequired", "SnapshotChanged", "MapChanged") else "CopyFailed"
    progress.failed(reason)
    if ticket:
        history.finish(ticket, reason)
    return reason


def _save_island_artifacts(
    store: IslandCacheStore, island_id: str, clean_pano: Frame, center_rect: Frame,
    meta: dict[str, Any], grid: WeightedTraversableGrid, obj_result: MapObjectResult,
    overrides: dict[str, Any], *, progress: MapBuildProgress,
    calibration: dict[str, Any] | None = None, export_diagnostic: bool = True,
    selection: CacheSnapshot | None = None, expected: tuple[str, int] | None = None,
) -> str:
    progress.stage("saving")
    store.publish_map(island_id, clean_pano, center_rect, meta, grid, obj_result, overrides, calibration,
                      expected=expected, verify=selection.verify if selection else None)
    active = reviewed_trees(obj_result.trees, overrides)
    progress.ready(island_id, meta, clean_pano.shape[1], clean_pano.shape[0], active, int(overrides.get("revision", 0) or 0))
    if not export_diagnostic:
        return ""
    return str(store.save_diagnostic(island_id, render_diagnostic_overlay(clean_pano, grid, obj_result, overrides=overrides)))


def _build_homography(sw: int, sh: int, cfg: RectifyConfig) -> Frame:
    return build_trapezoid_homography(
        sw, sh, cfg.top_width_ratio, cfg.center_x_ratio,
        ref_aspect=cfg.ref_aspect, normalize_aspect=cfg.normalize_aspect,
    )


def _remember_scan(
    runtime: Any, history: ScanHistory, source: StitchedPanorama, center: Frame, island_id: str, planet: str,
    *, visual: bool = False,
) -> str:
    try:
        return history.remember(source, center, island_id, planet, visual=visual)
    except (OSError, ValueError, TypeError, cv2.error) as exc:
        runtime.log(f"无法保存本次扫描历史：{exc}")
        return ""


def _publish_photo(
    runtime: Any, store: IslandCacheStore, source: StitchedPanorama, center: Frame, planet: str,
    detector: MapObjectDetector, progress: MapBuildProgress, history: ScanHistory,
    diagnostics: IslandPanoramaCache | None, reason: str,
) -> IslandMapTaskResult:
    try:
        meta, objects = save_photo(store, source, center, planet, detector, progress, reason=reason)
    except (OSError, ValueError, cv2.error) as exc:
        error = _publication_failed(progress, history, "", exc)
        runtime.log(f"无法保存独立实景图（{error}），保留原地图。")
        return IslandMapTaskResult(False, planet_name=planet, reason=error)
    target = meta["island_id"]
    _remember_scan(runtime, history, source, center, target, planet, visual=True)
    if diagnostics:
        _export_scan_tiles(runtime, store.island_dir(target), diagnostics, meta)
    fruit = sum(t.species == "fruit" for t in objects.trees)
    note = f"地形未核实（{reason}）。" if reason else ""
    runtime.log(f"{note}已独立保存实景图 {target[-6:]}，识别 {len(objects.trees)} 棵树。可标记和重新识别，未启用导航。")
    return IslandMapTaskResult(True, target, planet, len(objects.trees), fruit, len(objects.trees)-fruit,
                               len(objects.buildings), reason="visual_ready")


def run_island_map_init(
    runtime: Any, *, grid_rows: int = 4, grid_cols: int = 4, run_calibration: bool = False,
    allow_tree_loss: bool = False, preserve_overrides: bool = True, export_diagnostic: bool = True, auto_estimate_rectify: bool = False,
    rigid_mode: bool = True, scale: float = 1.0, resolution_px: int = 6, cache_root: Path | str | None = None,
    detector: MapObjectDetector | None = None, map_session: MapViewSession | None = None,
    motion_driver: Any | None = None, map_source: str = "pano", flat_map_dir: str | Path | None = None, game_cache_root: str | Path | None = None,
) -> IslandMapTaskResult:
    """执行岛屿地图初始化/重建：开图 → 最大倍率蛇形拼接 → 识别 → 建栅格 → 可选标定 → 落盘。"""
    # 判据是「M 图能不能打开」，不是「有没有回家按钮」——禾夏等主星球也带暖色按钮，
    # 用按钮分类会把正常星球误杀。开图失败后再用按钮解释原因。
    store, det = IslandCacheStore(cache_root), detector if detector is not None else ClassicalVoxelObjectDetector()
    mode = str(map_source or "pano").strip().lower()
    with MapBuildProgress(store.root, mode) as progress:
        if mode == "game_cache":
            try:
                snapshot = ScanHistory(store.root).settings().snapshot
                target = build_terrain_map(runtime, store, snapshot, game_cache_root, progress=progress)
            except (OSError, ValueError, cv2.error) as exc:
                reason = str(exc)
                hint = {
                    "CacheAccessRequired": "请先在「岛屿地图 → 建图设置」允许读取本机地形缓存。",
                    "ChooseSnapshot": "请先选择地形快照并保存。访岛时唯一快照也可能属于自家岛。",
                    "SnapshotChanged": "原快照已变化，请刷新建图设置，重新选择快照。",
                }.get(reason, "请检查游戏地形缓存是否完整。")
                runtime.log(f"缓存建图未完成。{hint}")
                reason = reason if reason.isidentifier() else "TerrainUnavailable"
                progress.failed(reason)
                return IslandMapTaskResult(False, reason=reason)
            meta = store.load_meta(target) or {}
            progress.ready(target, meta, meta["pano_w"], meta["pano_h"], [], store.load_overrides(target)["revision"])
            runtime.log(f"离线地形图 {target[-6:]} 已就绪。尚未核实当前岛屿，访岛请先独立扫描实景。")
            return IslandMapTaskResult(True, target, meta["planet_name"], reason="terrain_ready")
        history = ScanHistory(store.root)
        access = CacheAccess(store.root)
        is_flat_src = mode in ("flat", "flat_scan", "flat_map", "flat_cache")
        unavailable = ""
        try:
            # Plain external imports need no terrain permission. For A+B, bind
            # once before import and keep that exact selection on fallback.
            selected = history.settings_for_scan(game_cache_root) if mode == "flat_cache" else None
            if is_flat_src and mode != "flat_scan":
                flat_result = try_flat_map_source(
                    runtime, store=store, detector=det, map_source=mode, flat_map_dir=flat_map_dir,
                    resolution_px=resolution_px, export_diagnostic=export_diagnostic,
                    refresh_approach=_refresh_approach_points,
                    save_artifacts=partial(_save_island_artifacts, progress=progress),
                    result_cls=IslandMapTaskResult, game_cache_root=game_cache_root,
                    selection=selected[1] if selected else None,
                )
                if isinstance(flat_result, FlatPhoto):
                    photo = StitchedPanorama(flat_result.image, {"stitch_mode": "flat_map", "tile_count": 1}, None)
                    return _publish_photo(runtime, store, photo, flat_result.image, flat_result.planet, det,
                                          progress, history, None, flat_result.reason)
                if flat_result is not None:
                    if not flat_result.succeeded:
                        progress.failed(flat_result.reason)
                    return flat_result
            if selected:
                settings, captured = selected
            elif mode == "visual" or is_flat_src:
                settings, captured = history.settings(), None
            else:
                try:
                    settings, captured = history.settings_for_scan(game_cache_root)
                except (OSError, ValueError) as exc:
                    # A known stale binding is actionable before a long sweep.
                    # An explicit photo never consults the binding. A rewrite
                    # during capture still leaves a recoverable photograph.
                    if str(exc) == "SnapshotChanged":
                        raise
                    settings, captured = history.settings(), None
                    unavailable = "CacheAccessRequired" if str(exc) == "CacheAccessRequired" else "SnapshotChanged"
        except (OSError, ValueError) as exc:
            reason = str(exc) if str(exc) in ("ChooseSnapshot", "CacheAccessRequired") else "SnapshotChanged"
            if reason == "SnapshotChanged":
                runtime.log("缓存已变化，未开始扫描。请在快照列表核对当前岛并重新设为任务快照。已有高清图可在最近四次高清扫描中重配准为副本，访岛可用独立实景扫描。")
            else:
                runtime.log(f"请在建图设置确认授权和本次岛屿的地形快照（{reason}）。")
            progress.failed(reason)
            return IslandMapTaskResult(succeeded=False, reason=reason)
        session = map_session if map_session is not None else MapViewSession()
        tmp_dir = store.root / "_tmp_stitch"
        pano_cache = IslandPanoramaCache(cache_dir=tmp_dir, config=ISLAND_2D_CONFIG, scale=scale)
        if captured:
            runtime.log("切换高清和平面扫描时会另存复核副本。仅同一地形快照、网格与配准均通过时迁移标记。")
        else:
            runtime.log("本次独立保存实景图，可复核树木和标记，不覆盖其他岛屿或启动导航。")
        use_rigid = bool(rigid_mode) and not bool(auto_estimate_rectify) and not is_flat_src
        rect_cfg = (
            RectifyConfig(top_width_ratio=1.0, source="flat_chunk_grid") if is_flat_src
            else RectifyConfig()
        )
        planet_name = "home"
        center_rect: Frame | None = None
        h_rect: Frame | None = None
        start_pose_pano: tuple[tuple[float, float], float, bool] | None = None

        try:
            with session.open(runtime, max_escapes=_SCAN_MAX_ESCAPES) as open_frame:
                if open_frame is None or runtime.stopped:
                    failure = _scan_open_failure(runtime, session)
                    if failure.reason != "interrupted":
                        progress.failed(failure.reason)
                    return failure
                pano_cache.bind_horizontal_scale(horizontal_scale_of(runtime))
                planet_name = read_planet_name(runtime, open_frame)
                progress.stage("zooming", planet=planet_name)
                views = _scan_views(runtime, session, open_frame, pano_cache)
                if views is None:
                    if not runtime.stopped:
                        progress.failed("zoom_unconfirmed")
                    return IslandMapTaskResult(False, reason="interrupted" if runtime.stopped else "zoom_unconfirmed")
                center_rect, center_frame = views
                progress.stage("anchoring")
                if use_rigid:
                    rect_cfg, h_rect = pano_cache.max_zoom_rectification()
                elif is_flat_src:
                    h_rect = np.eye(3, dtype=np.float64)
                else:
                    strip = pano_cache.crop_map_strip(center_frame)
                    if auto_estimate_rectify:
                        rect_cfg = estimate_trapezoid_from_image(strip)
                    h_rect = _build_homography(strip.shape[1], strip.shape[0], rect_cfg)
                if is_flat_src:
                    from ._flat_wasd import capture_wasd, stitch_wasd
                    rows = capture_wasd(
                        runtime, zoom_clicks=0, on_capture=progress.captured, on_stage=progress.stage,
                        failed_tiles=store.root / f"_flat_{progress.scan_id}" if export_diagnostic else None,
                        on_conflict=progress.conflict,
                    )
                    if rows:
                        progress.stitching()
                    ok_scan = bool(rows) and stitch_wasd(
                        rows, pano_cache, runtime, diagnostic_id=progress.scan_id if export_diagnostic else None,
                        on_conflict=progress.conflict,
                    )
                else:
                    ok_scan = _sweep_2d_rectified(pano_cache, runtime, center_frame, session, h_rect, grid_rows, grid_cols, settings=settings, progress=progress, rigid_mode=use_rigid)
                if not ok_scan:
                    if export_diagnostic and pano_cache.last_raw_tiles:
                        fail_id = match_existing_island_id(store.root, planet_name, center_rect) or build_island_id(planet_name, center_rect)
                        dumped = _dump_debug_tiles(store.root / f"_failed_{fail_id}" / "debug_tiles", pano_cache.last_raw_tiles, cache=pano_cache)
                        if dumped:
                            runtime.log(f"已导出失败原始瓦片供排查：{dumped}")
                    if not runtime.stopped:
                        progress.failed("stitch_failed")
                    return IslandMapTaskResult(succeeded=False, planet_name=planet_name, reason="stitch_failed")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        assert center_rect is not None and h_rect is not None
        source = pano_cache.stitched_panorama()
        raw, used, _ = pano_cache.stitch_diagnostics()
        height, width = source.image.shape[:2]
        runtime.log(f"全景拼接完成（{used}/{raw} 块，{width}×{height}），正在识别树木/建筑与构建导航栅格…")
        progress.stage("analysis", size=(source.image.shape[1], source.image.shape[0]))
        # Keep the original pixels and camera metadata separate from proposed
        # world transforms. A rejected projection must not leak into the photo.
        photo = source
        source = replace(photo, metadata=dict(photo.metadata))
        selection, cache_world = (_probe_game_cache_world(
            runtime, access, source.metadata, game_cache_root, fresh_scan=True, selected=captured,
        ) if captured else (None, None))
        if cache_world is not None and (beach := cache_world.layers.get("Beach")) is not None:
            source = pano_cache.with_south_water(source, beach.mask.shape)
        standalone = mode == "visual" or (cache_world is None and bool(source.metadata.get("stitch_mode")))
        diagnostics = pano_cache if export_diagnostic else None
        if standalone:
            return _publish_photo(runtime, store, photo, center_rect, planet_name, det, progress, history,
                                  diagnostics, "SnapshotChanged" if captured else unavailable)
        manual = nameplate(store.root)
        self_name = manual or load_player_name(store.root)
        exclude_planet = excluded_planet(manual, planet_name)
        det_pose = locate_player_on_pano_detailed(
            pano_cache, center_frame, h_rect, ocr_fn=getattr(runtime, "ocr", None),
            self_name=self_name or None, planet_name=exclude_planet, min_conf=0.38,
        )
        if (det_pose is not None and det_pose.discovered_name and not self_name
                and not det_pose.ambiguous and centered(det_pose.frame_xy, horizontal_scale_of(runtime))):
            self_name = _clean_player_name_token(det_pose.discovered_name, planet_name=planet_name)
        if not self_name and not pano_cache.uses_max_zoom:
            self_name = _clean_player_name_token(
                _read_self_name(
                    runtime, center_frame,
                    detect_map_player_pose(center_frame, horizontal_scale=horizontal_scale_of(runtime)),
                ),
                planet_name=planet_name,
            )
        if det_pose is not None and det_pose.pano_xy is not None:
            start_pose_pano = (det_pose.pano_xy, det_pose.yaw_deg, bool(det_pose.yaw_known))
        existing_id = match_existing_island_id(store.root, planet_name, center_rect)
        # 双保险：匹配层已按星球名硬过滤，这里再校验目录前缀，防止历史脏目录被继续覆盖。
        if existing_id is not None and not _same_planet_dir(existing_id, planet_name):
            runtime.log(f"[警告] 复用的岛屿目录 {existing_id} 与当前星球「{planet_name}」不符，改为新建目录。")
            existing_id = None
        island_id = store.resolve_import_id(
            existing_id or build_island_id(planet_name, center_rect), source.metadata,
        )
        existing_id = island_id if store.load_meta(island_id) else None
        # The history entry describes the camera input, never a speculative
        # transform. Defer its encoding until we know which image owns it.
        original = replace(source, metadata=dict(source.metadata))
        fallback = ""
        try:
            if captured and cache_world is None:
                raise ScanRegistrationError("TerrainUnavailable")
            scan = _assemble_island_scan(
                runtime, store=store, island_id=island_id, source=source, allow_tree_loss=allow_tree_loss, progress=progress,
                detector=det, resolution_px=resolution_px, cache_world=cache_world,
                chosen_cache=selection.cache if selection else None,
                rect_cfg=rect_cfg, h_rect=h_rect, preserve=bool(existing_id and preserve_overrides),
            )
        except ScanRegistrationError as exc:
            if str(exc) in ("TerrainUnconfirmed", "TerrainUnavailable", "ShorelineMismatch", "ShorelineClipped",
                            "GridAlignmentUnavailable", "GridAlignmentConflict", "ScanAlignmentLost", "CoastClipped"):
                fallback = str(exc)
            else:
                ticket = _remember_scan(runtime, history, original, center_rect, island_id, planet_name)
                progress.failed(str(exc))
                if ticket:
                    history.finish(ticket, str(exc))
                return _scan_rejected(runtime, store, island_id, planet_name, exc, diagnostics, preview=source.image)
        # Leave the exception scope to release the rejected warp, masks and
        # previous panorama before detecting objects in the independent scan.
        if fallback:
            return _publish_photo(runtime, store, photo, center_rect, planet_name, det, progress, history,
                                  diagnostics, fallback)
        ticket = _remember_scan(runtime, history, original, center_rect, island_id, planet_name)
        if scan.review:
            try:
                return _save_review_copy(runtime, store, island_id, planet_name, center_rect, scan, history=history,
                                         ticket=ticket, progress=progress, selection=selection, diagnostics=diagnostics)
            except ScanRegistrationError as exc:
                progress.failed(str(exc))
                if ticket:
                    history.finish(ticket, str(exc))
                return _scan_rejected(runtime, store, island_id, planet_name, exc, diagnostics, preview=source.image)
        clean_pano, grid, meta = scan.image, scan.grid, scan.meta
        obj_result, overrides = scan.objects, scan.overrides
        prev_cal = store.load_calibration(island_id) if existing_id else default_calibration()
        calibration = dict(prev_cal)
        # 清洗既有 calibration.json 中可能残留的低置信度/单字符脏昵称（如实机 "1"）。
        cal_name = _clean_player_name_token(str(calibration.get("self_player_name") or ""), planet_name=planet_name)
        calibration["self_player_name"] = self_name or cal_name
        if not self_name and cal_name:
            self_name = cal_name

        if run_calibration and not runtime.stopped:
            progress.stage("calibrating")
            calibration_cache, h_rect = IslandPanoramaCache.from_memory(
                clean_pano, meta, cache_dir=tmp_dir, runtime_horizontal_scale=horizontal_scale_of(runtime),
            )
            # A pre-crop pose cannot be used on the rectified image.
            if meta.get("scan_alignment") or meta.get("flat_rectified") or clean_pano.shape != source.image.shape:
                start_pose_pano = None
            eff_r, eff_c = clamp_reprobe_grid(meta, grid_rows, grid_cols)
            active_driver = _try_build_motion_driver(runtime) if motion_driver is None else motion_driver
            if start_pose_pano is None and active_driver is not None:
                anc = reprobe_player_on_map(
                    runtime, calibration_cache, h_rect, self_name=self_name or None, planet_name=exclude_planet,
                    grid_rows=eff_r, grid_cols=eff_c, map_session=session,
                )
                if anc is not None:
                    start_pose_pano = ((anc.x, anc.y), anc.yaw_deg, bool(anc.yaw_known))
                    if not self_name and anc.discovered_name:
                        self_name = _clean_player_name_token(anc.discovered_name, planet_name=planet_name)
            avoid_pts = [(t.x, t.y) for t in obj_result.trees if not t.removed]
            calibration = run_safe_auto_calibration(
                runtime, calibration_cache, grid, start_pose_pano, h_rect, map_session=session, motion_driver=active_driver,
                self_name=self_name, planet_name=exclude_planet, grid_rows=eff_r, grid_cols=eff_c,
                base_calibration=calibration, avoid_points=avoid_pts,
            )
        calibration = preserve_calibration_if_fallback(prev_cal, calibration, runtime.log)
        if manual:
            calibration["self_player_name"] = cal_name
        elif self_name:
            calibration["self_player_name"] = self_name
            save_player_name(self_name, store.root)

        ph, pw = clean_pano.shape[:2]
        meta.update({
            "island_id": island_id, "planet_name": planet_name, "center_dhash": compute_center_dhash(center_rect),
            "built_at": _dt.datetime.now().isoformat(timespec="seconds"),
        })
        try:
            diag_path = _save_island_artifacts(
                store, island_id, clean_pano, center_rect, meta, grid, obj_result, overrides,
                selection=selection, expected=scan.expected,
                progress=progress, calibration=calibration, export_diagnostic=export_diagnostic,
            )
        except (OSError, ValueError, cv2.error) as exc:
            reason = _publication_failed(progress, history, ticket, exc)
            return IslandMapTaskResult(False, island_id, planet_name, reason=reason)
        used_n, raw_n, rej_n = int(meta.get("tile_count", 0) or 0), int(meta.get("raw_tile_count", 0) or 0), int(meta.get("rejected_count", 0) or 0)
        raw_n = raw_n or used_n
        if ticket:
            history.finish(ticket, "ready")
        if export_diagnostic:
            _export_scan_tiles(runtime, store.island_dir(island_id), pano_cache, meta)
        active = reviewed_trees(obj_result.trees, overrides)
        fruit_n = sum(1 for t in active if t.species == "fruit")
        plain_n = len(active) - fruit_n
        ph, pw = clean_pano.shape[:2]
        gr, gc, exp_n = int(meta.get("grid_rows", grid_rows) or grid_rows), int(meta.get("grid_cols", grid_cols) or grid_cols), int(meta.get("expanded_tiles", 0) or 0)
        cov_s = format_coverage_summary(meta)
        # WASD 全岛扫描的实际行列数和 grid_rows/grid_cols（4×4 的旧参数）无关，
        # 日志照抄后者会让人以为只扫了 16 块。
        stitch_sum = meta.get("stitch") if isinstance(meta.get("stitch"), dict) else None
        row_ids = stitch_sum.get("row_ids") if isinstance(stitch_sum, dict) else None
        if isinstance(row_ids, list) and row_ids:
            grid_desc = f"（{len(row_ids)}行×{max(len(r) for r in row_ids)}张"
            grid_desc += f"，扩扫+{exp_n}）" if exp_n > 0 else "）"
        else:
            grid_desc = f"（{gr}×{gc}" + (f"，扩扫+{exp_n}）" if exp_n > 0 else "）")
        runtime.log(
            f"岛屿地图初始化完成：{island_id}（{planet_name}），拼接={used_n}/{raw_n} 块{grid_desc}、尺寸={pw}×{ph}，"
            f"{(cov_s + '，') if cov_s else ''}识别树木 {len(active)} 棵（果树 {fruit_n} / 普通 {plain_n}）、建筑 {len(obj_result.buildings)} 处，"
            f"自动标定={'成功' if calibration.get('calibrated') else '默认回退'}。"
        )
        return IslandMapTaskResult(True, island_id, planet_name, len(active), fruit_n, plain_n, len(obj_result.buildings), bool(calibration.get("calibrated")), diag_path, "ok")


def run_island_map_update(
    runtime: Any, *, grid_rows: int = 4, grid_cols: int = 4, export_diagnostic: bool = True,
    allow_tree_loss: bool = False,
    rigid_mode: bool = True, scale: float = 1.0, resolution_px: int = 6, match_radius_px: float = 18.0,
    cache_root: Path | str | None = None, detector: MapObjectDetector | None = None,
    map_session: MapViewSession | None = None, game_cache_root: Path | str | None = None,
) -> IslandMapTaskResult:
    """增量更新既有岛屿底图与树点：保留 overrides、calibration 与摇果后 `fruit` 树种。"""
    store = IslandCacheStore(cache_root)
    with MapBuildProgress(store.root) as progress:
        history = ScanHistory(store.root)
        access = CacheAccess(store.root)
        try:
            settings, captured = history.settings_for_scan(game_cache_root)
        except (OSError, ValueError) as exc:
            reason = str(exc) if str(exc) in ("ChooseSnapshot", "CacheAccessRequired") else "SnapshotChanged"
            runtime.log(f"请在建图设置确认授权和本次岛屿的地形快照（{reason}）。")
            progress.failed(reason)
            return IslandMapTaskResult(succeeded=False, reason=reason)
        det = detector if detector is not None else ClassicalVoxelObjectDetector()
        session = map_session if map_session is not None else MapViewSession()
        tmp_dir = store.root / "_tmp_stitch"
        pano_cache = IslandPanoramaCache(cache_dir=tmp_dir, config=ISLAND_2D_CONFIG, scale=scale)
        planet_name, island_id = "home", None
        rect_cfg = RectifyConfig()
        center_rect: Frame | None = None
        h_rect: Frame | None = None

        try:
            with session.open(runtime, max_escapes=_SCAN_MAX_ESCAPES) as open_frame:
                if open_frame is None or runtime.stopped:
                    failure = _scan_open_failure(runtime, session)
                    if failure.reason != "interrupted":
                        progress.failed(failure.reason)
                    return failure
                pano_cache.bind_horizontal_scale(horizontal_scale_of(runtime))
                planet_name = read_planet_name(runtime, open_frame)
                progress.stage("zooming", planet=planet_name)
                views = _scan_views(runtime, session, open_frame, pano_cache)
                if views is None:
                    if not runtime.stopped:
                        progress.failed("zoom_unconfirmed")
                    return IslandMapTaskResult(False, reason="interrupted" if runtime.stopped else "zoom_unconfirmed")
                center_rect, center_frame = views
                progress.stage("anchoring")
                island_id = match_existing_island_id(store.root, planet_name, center_rect)
                if island_id is not None and not _same_planet_dir(island_id, planet_name):
                    runtime.log(f"[警告] 增量更新匹配到 {island_id}，与当前星球「{planet_name}」不符，放弃复用。")
                    island_id = None
                if island_id is None:
                    runtime.log(f"未找到星球「{planet_name}」的既有地图缓存，请先执行「岛屿地图初始化」。")
                    progress.failed("cache_not_found")
                    return IslandMapTaskResult(succeeded=False, planet_name=planet_name, reason="cache_not_found")
                existing = store.load_meta(island_id) or {}
                if existing.get("game_cache"):
                    try:
                        if not captured:
                            access.require()
                            raise ValueError("ChooseSnapshot")
                        captured.bound_grid(existing, legacy_choice=True)
                    except (OSError, ValueError) as exc:
                        reason = str(exc) if str(exc) in ("CacheAccessRequired", "TerrainUnavailable", "ChooseSnapshot") else "island_changed"
                        runtime.log("未开始采集。请核对原岛的地形快照与读取权限，换岛请重新初始化。")
                        progress.failed(reason)
                        return IslandMapTaskResult(False, island_id, planet_name, reason=reason)
                    if existing.get("stitch_mode") == "flat_wasd_rows":
                        runtime.log("本次只更新同一快照的高清副本，保留平面图与标记。")
                if rigid_mode:
                    rect_cfg, h_rect = pano_cache.max_zoom_rectification()
                else:
                    sh, sw = pano_cache.crop_map_strip(center_frame).shape[:2]
                    rect_cfg = RectifyConfig.from_dict(existing.get("rectify"))
                    h_rect = _build_homography(sw, sh, rect_cfg)
                if not _sweep_2d_rectified(pano_cache, runtime, center_frame, session, h_rect, grid_rows, grid_cols, settings=settings, progress=progress, rigid_mode=bool(rigid_mode)):
                    if export_diagnostic and pano_cache.last_raw_tiles:
                        dumped = _dump_debug_tiles(store.root / f"_failed_{island_id}" / "debug_tiles", pano_cache.last_raw_tiles, cache=pano_cache)
                        if dumped:
                            runtime.log(f"已导出失败原始瓦片供排查：{dumped}")
                    if not runtime.stopped:
                        progress.failed("stitch_failed")
                    return IslandMapTaskResult(succeeded=False, island_id=island_id, planet_name=planet_name, reason="stitch_failed")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        assert island_id is not None and center_rect is not None and h_rect is not None
        existing = store.load_meta(island_id) or {}
        source = pano_cache.stitched_panorama(existing)
        progress.stage("analysis", size=(source.image.shape[1], source.image.shape[0]))
        selection, cache_world = _probe_game_cache_world(
            runtime, access, source.metadata, game_cache_root, fresh_scan=True, selected=captured,
        )
        if cache_world is not None and (beach := cache_world.layers.get("Beach")) is not None:
            source = pano_cache.with_south_water(source, beach.mask.shape)
        target = store.resolve_import_id(island_id, source.metadata)
        if target != island_id:
            if (store.load_meta(target) or {}).get("tree_review_of") != island_id:
                runtime.log("当前游戏缓存与原岛屿身份不一致，已取消增量更新。请回到原岛或重新初始化。")
                progress.failed("island_changed")
                return IslandMapTaskResult(False, island_id, planet_name, reason="island_changed")
            island_id = target
        ticket = _remember_scan(runtime, history, source, center_rect, island_id, planet_name)
        try:
            if cache_world is None and (captured or source.metadata.get("stitch_mode") == "planar_grid"):
                reason = "TerrainUnavailable" if access.status() == "allowed" else "CacheAccessRequired"
                raise ScanRegistrationError(reason)
            scan = _assemble_island_scan(
                runtime, store=store, island_id=island_id, source=source, allow_tree_loss=allow_tree_loss, progress=progress,
                detector=det, resolution_px=resolution_px, cache_world=cache_world,
                chosen_cache=selection.cache if selection else None,
                rect_cfg=rect_cfg, h_rect=h_rect, preserve=True, match_radius_px=match_radius_px,
            )
            if scan.review:
                return _save_review_copy(runtime, store, island_id, planet_name, center_rect, scan, history=history,
                                         ticket=ticket, progress=progress, selection=selection,
                                         diagnostics=pano_cache if export_diagnostic else None)
        except ScanRegistrationError as exc:
            progress.failed(str(exc))
            if ticket:
                history.finish(ticket, str(exc))
            return _scan_rejected(
                runtime, store, island_id, planet_name, exc, pano_cache if export_diagnostic else None,
                preview=source.image,
            )
        clean_pano, grid, meta = scan.image, scan.grid, scan.meta
        merged, updated_ov = scan.objects, scan.overrides
        shift_xy = meta["align_shift_xy"]
        old_cal = store.load_calibration(island_id)
        meta.update({
            "island_id": island_id, "planet_name": planet_name, "center_dhash": compute_center_dhash(center_rect),
            "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        })
        # calibration=None 保持既有 calibration.json 不被覆盖。
        try:
            diag_path = _save_island_artifacts(
                store, island_id, clean_pano, center_rect, meta, grid, merged, updated_ov,
                selection=selection, expected=scan.expected,
                progress=progress, calibration=None, export_diagnostic=export_diagnostic,
            )
        except (OSError, ValueError, cv2.error) as exc:
            reason = _publication_failed(progress, history, ticket, exc)
            return IslandMapTaskResult(False, island_id, planet_name, reason=reason)
        used_n = int(meta.get("tile_count", 0) or 0)
        raw_n = int(meta.get("raw_tile_count", used_n) or used_n)
        if ticket:
            history.finish(ticket, "ready")
        if export_diagnostic:
            _export_scan_tiles(runtime, store.island_dir(island_id), pano_cache, meta)
        active = reviewed_trees(merged.trees, updated_ov)
        fruit_n = sum(1 for t in active if t.species == "fruit")
        plain_n = len(active) - fruit_n
        ph, pw = clean_pano.shape[:2]
        runtime.log(
            f"岛屿地图更新完成：{island_id}（拼接={used_n}/{raw_n} 块、尺寸={pw}×{ph}，平移={shift_xy[0]:+.1f},{shift_xy[1]:+.1f}px），"
            f"树木 {len(active)} 棵（果树 {fruit_n} / 普通 {plain_n}，保种果树 {int(merged.meta.get('preserved_fruit_count', 0))}）。"
        )
        return IslandMapTaskResult(True, island_id, planet_name, len(active), fruit_n, plain_n, len(merged.buildings), bool(old_cal.get("calibrated")), diag_path, "ok")


def _try_build_motion_driver(runtime: Runtime) -> Any | None:
    try:
        from maapetit.agent.navigation.controller import ForegroundInput
        from maapetit.agent.navigation.motion import ForegroundMotionDriver

        return ForegroundMotionDriver(
            runtime,
            ForegroundInput(runtime.controller, lambda: runtime.stopped, bindings=getattr(runtime, "game_keys", None)),
        )
    except (TaskStopped, GameWindowClosed):
        raise
    except Exception:
        return None


@agent_action("maapetit.island_map_init")
class IslandMapInitAction(CustomAction):
    """岛屿 `M` 地图初始化 / 重建动作。"""

    def run(self, context, argv):
        params = parse_custom_param(getattr(argv, "custom_action_param", None), "岛屿地图初始化参数")
        run_cal = _parse_bool(params.get("run_calibration"), False)
        runtime = Runtime(context, island_map=True)
        return run_island_map_init(
            runtime,
            grid_rows=_parse_grid_dim(params.get("grid_rows", 4), 4),
            grid_cols=_parse_grid_dim(params.get("grid_cols", 4), 4),
            run_calibration=run_cal,
            preserve_overrides=_parse_bool(params.get("preserve_overrides"), True),
            export_diagnostic=_parse_bool(params.get("export_diagnostic"), True),
            allow_tree_loss=_parse_bool(params.get("allow_tree_loss"), False),
            map_source=str(params.get("map_source", "pano") or "pano"),
            flat_map_dir=params.get("flat_map_dir") or None,
            game_cache_root=params.get("game_cache_root") or None,
            motion_driver=_try_build_motion_driver(runtime) if run_cal else None,
        ).succeeded


@agent_action("maapetit.island_map_update")
class IslandMapUpdateAction(CustomAction):
    """岛屿 `M` 地图增量更新动作。"""

    def run(self, context, argv):
        params = parse_custom_param(getattr(argv, "custom_action_param", None), "岛屿地图更新参数")
        runtime = Runtime(context, island_map=True)
        return run_island_map_update(
            runtime,
            grid_rows=_parse_grid_dim(params.get("grid_rows", 4), 4),
            grid_cols=_parse_grid_dim(params.get("grid_cols", 4), 4),
            export_diagnostic=_parse_bool(params.get("export_diagnostic"), True),
            allow_tree_loss=_parse_bool(params.get("allow_tree_loss"), False),
            game_cache_root=params.get("game_cache_root") or None,
        ).succeeded
