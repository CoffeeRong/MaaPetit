"""小地图实时定点寻路测试动作（`maapetit.minimap_goto`）。

支持在小地图上任意点击目标坐标（或通过任务参数写入 `cache/runtime/minimap_nav_target.json`）：
1. 加载已对齐 16×16 世界栅格与 3D 高度跳边（`HeightTerrain`）的岛屿缓存；
2. 自动打开 `M` 大地图闭环定位角色当前精确位置与镜头航向；
3. 执行 2.5D 加权 A* 路线规划，实时向任务日志与悬浮小地图输出路线摘要、路点/跳跃点明细与进度；
4. 闭环驱动角色前往目标点（支持途中随时在小地图重新点选新终点即时热重规划，以及到达后待命连续点选）。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from pathlib import Path
import time
from typing import Any

import numpy as np
from maa.custom_action import CustomAction

from maapetit.agent.img_types import Frame
from maapetit.agent.game_view import horizontal_scale_of
from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.jump_vision import has_jump_prompt
from maapetit.agent.navigation.coordinates import IslandCoordinateMapper, IslandElevationProvider
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.map_nameplate import map_identity
from maapetit.agent.navigation.map_panorama import ISLAND_2D_CONFIG, IslandPanoramaCache
from maapetit.agent.navigation.map_session import MapViewSession
from maapetit.agent.navigation.metric_field import MetricField
from maapetit.agent.navigation.minimap_bridge import MinimapStatePublisher, read_minimap_nav_target
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.navigation.motion import JumpThrottler, pitch_to_top_down
from maapetit.agent.navigation.nav_events import (
    GpsTrailTracker,
    NavEventWriter,
    NavRunManifest,
    elevation_to_layer,
    make_run_id,
    save_cache_terrain_preview,
)
from maapetit.agent.navigation.odometry import StallDetector, VisualOdometry2D, scene_motion
from maapetit.agent.navigation.pose_fusion import PlayerMapAnchor, PoseConfig, PoseEstimator2D, reprobe_player_on_map
from maapetit.agent.navigation.weighted_grid import WeightedPath, WeightedTraversableGrid, weighted_astar_plan
from maapetit.agent.registration import agent_action
from maapetit.agent.task_control import TaskStopped

from ._island_flat import attach_terrain_from_meta


@dataclass(frozen=True)
class MinimapGotoResult:
    """小地图定点寻路执行结果。"""

    succeeded: bool
    island_id: str = ""
    reached_targets: int = 0
    final_xy: tuple[float, float] | None = None
    reason: str = ""


def _angle_diff_deg(a: float, b: float) -> float:
    return ((float(b) - float(a) + 180.0) % 360.0) - 180.0


def _bearing_deg(x0: float, y0: float, x1: float, y1: float) -> float:
    return math.degrees(math.atan2(float(x1) - float(x0), -(float(y1) - float(y0)))) % 360.0


def _cell_desc(
    grid: WeightedTraversableGrid, wg: WorldGrid | None, x: float, y: float,
) -> str:
    col, row = grid.world_to_cell(x, y)
    parts = [f"格({col},{row})"]
    if wg is not None:
        gx = wg.gx_min + col
        gz = wg.gz_min + wg.height - 1 - row
        parts.append(f"区块({gx},{gz})")
    if grid.terrain is not None:
        th, tw = grid.terrain.height.shape
        if 0 <= row < th and 0 <= col < tw:
            hv = float(grid.terrain.height[row, col])
            if math.isfinite(hv):
                parts.append(f"h={hv:+.2f}m")
    return " ".join(parts)


def _path_length_meters(path: WeightedPath, px_per_meter: float) -> float:
    wps = path.waypoints
    if len(wps) < 2:
        return 0.0
    px_len = sum(
        math.hypot(wps[i + 1].x - wps[i].x, wps[i + 1].y - wps[i].y)
        for i in range(len(wps) - 1)
    )
    return px_len / max(1e-3, float(px_per_meter))


def _remaining_meters(
    px: float, py: float, wps: tuple[Any, ...], wp_idx: int, px_per_meter: float,
) -> float:
    if not wps or wp_idx >= len(wps):
        return 0.0
    total_px = math.hypot(wps[wp_idx].x - px, wps[wp_idx].y - py)
    for i in range(wp_idx, len(wps) - 1):
        total_px += math.hypot(wps[i + 1].x - wps[i].x, wps[i + 1].y - wps[i].y)
    return total_px / max(1e-3, float(px_per_meter))


def _format_waypoints_detail(
    wps: tuple[Any, ...], grid: WeightedTraversableGrid, wg: WorldGrid | None, max_items: int = 18,
) -> str:
    tokens: list[str] = []
    limit = max(4, int(max_items))
    indices = list(range(len(wps))) if len(wps) <= limit else (
        list(range(limit - 2)) + [-1, len(wps) - 1]
    )
    for idx in indices:
        if idx == -1:
            tokens.append(f"…(省{len(wps) - (limit - 1)}点)…")
            continue
        wp = wps[idx]
        col, row = grid.world_to_cell(wp.x, wp.y)
        coord_tag = f"{wg.gx_min + col},{wg.gz_min + wg.height - 1 - row}" if wg is not None else f"{col},{row}"
        htag = ""
        if grid.terrain is not None and 0 <= row < grid.terrain.height.shape[0] and 0 <= col < grid.terrain.height.shape[1]:
            hv = float(grid.terrain.height[row, col])
            if math.isfinite(hv):
                htag = f"@{hv:+.1f}m"
        jtag = "[跳]" if getattr(wp, "jump", False) else ""
        tokens.append(f"#{idx}({wp.x:.0f},{wp.y:.0f}|g:{coord_tag}{htag}){jtag}")
    return " → ".join(tokens)


def _build_in_memory_pano_cache(
    pano_bgr: Frame, meta: dict[str, Any], tmp_dir: Path, runtime: Any | None = None,
) -> tuple[IslandPanoramaCache, Frame]:
    rt_hs = horizontal_scale_of(runtime) if runtime is not None else None
    return IslandPanoramaCache.from_memory(
        pano_bgr,
        meta,
        cache_dir=tmp_dir,
        config=ISLAND_2D_CONFIG,
        runtime_horizontal_scale=rt_hs,
    )


def _try_build_motion_driver(runtime: Any) -> Any | None:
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


def _build_pose_config(cal: dict[str, Any], res_px: int, cell_m: float) -> PoseConfig:
    px_per_m = float(res_px) / max(0.1, float(cell_m))
    # 默认速度按当前底图每米像素数（32px/0.6m = 53.33 px/m）精确换算：walk=2.924 m/s, sprint=4.148 m/s。
    walk_default = 2.924 * px_per_m
    sprint_default = 4.148 * px_per_m
    slow_default = 0.857 * px_per_m
    cal_flagged = bool(cal.get("calibrated"))
    raw_walk = float(cal.get("v_walk_px_s") or 0.0)
    raw_sprint = float(cal.get("v_sprint_px_s") or 0.0)
    use_cal_speed = cal_flagged and (0.55 * walk_default <= raw_walk <= 1.65 * walk_default)
    v_walk = raw_walk if use_cal_speed else walk_default
    v_sprint = raw_sprint if (use_cal_speed and raw_sprint > raw_walk) else sprint_default
    dpp = float(cal.get("deg_per_mouse_px") or 0.046)
    dpp_src = str(cal.get("dpp_source") or "")
    return PoseConfig(
        v_walk_px_s=v_walk,
        v_sprint_px_s=v_sprint,
        v_sprint_burst_px_s=v_sprint * 1.18,
        v_slow_walk_px_s=slow_default,
        deg_per_mouse_px=dpp,
        dpp_source=dpp_src,
        tile_px=float(res_px),
        sigma_xy_init=max(2.0, res_px * 0.20),
        sigma_xy_floor=max(1.5, res_px * 0.12),
        sigma_reprobe_thresh=max(18.0, res_px * 2.4),
        sigma_yaw_thresh=24.0,
        min_reprobe_cooldown_sec=4.5,
    )


def _locate_player_anchor(
    runtime: Any,
    pano_cache: IslandPanoramaCache,
    h_rect: Frame,
    *,
    session: MapViewSession,
    self_name: str,
    planet_name: str,
    predicted_xy: tuple[float, float] | None = None,
    coord_mapper: IslandCoordinateMapper | None = None,
) -> PlayerMapAnchor | None:
    eff_r, eff_c, zoom_modes = pano_cache.reprobe_profile(4, 4)
    ctx = getattr(runtime, "context", None) or getattr(runtime, "_context", None)
    for zmode in zoom_modes:
        if runtime.stopped:
            return None
        anc = reprobe_player_on_map(
            runtime,
            pano_cache,
            h_rect,
            predicted_xy=predicted_xy,
            self_name=self_name or None,
            planet_name=planet_name or None,
            grid_rows=eff_r,
            grid_cols=eff_c,
            map_session=session,
            zoom_mode=zmode,
            coord_mapper=coord_mapper,
            context=ctx,
        )
        if anc is not None:
            return anc
    return None


def run_minimap_goto(
    runtime: Any,
    *,
    island_id: str = "",
    target_x: float | None = None,
    target_y: float | None = None,
    standby_sec: float = 25.0,
    expected_map: str = "",
    expected_edits: int | None = None,
    max_leg_sec: float = 150.0,
    cache_root: Path | str | None = None,
    motion_driver: Any | None = None,
    map_session: MapViewSession | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> MinimapGotoResult:
    """读取小地图定点目标并执行实时闭环寻路与路线日志输出。"""
    store = IslandCacheStore(cache_root)
    runtime_base = store.root.parent if store.root.name == "islands" else store.root
    nav_cmd = read_minimap_nav_target(runtime_base)
    active_seq = int(nav_cmd["seq"]) if nav_cmd is not None else 0
    from_target_file = nav_cmd is not None and (target_x is None or target_y is None)

    if target_x is not None and target_y is not None:
        tx, ty = float(target_x), float(target_y)
        cid = str(island_id or (nav_cmd["island_id"] if nav_cmd else "") or "").strip()
    elif nav_cmd is not None:
        if island_id and island_id != nav_cmd["island_id"]:
            return MinimapGotoResult(False, island_id=island_id, reason="MapChanged")
        tx, ty = float(nav_cmd["x"]), float(nav_cmd["y"])
        cid = str(island_id or nav_cmd["island_id"] or "").strip()
    else:
        runtime.log("未设置定点目标。请在「岛屿地图」添加一个航点并点击「设为定点目标」，或在悬浮小地图选点后点击「仅设目标」，再启动此任务。")
        return MinimapGotoResult(False, reason="no_target")

    if not cid:
        cached_ids = store.list_island_ids()
        if not cached_ids:
            runtime.log("定点寻路中止：未找到任何岛屿地图缓存，请先执行「岛屿地图初始化」。")
            return MinimapGotoResult(False, reason="no_island_cache")
        if len(cached_ids) > 1:
            runtime.log("定点寻路中止：找到多个岛屿地图缓存，请指定 island_id。")
            return MinimapGotoResult(False, reason="ambiguous_island_cache")
        cid = cached_ids[0]

    pano = store.load_pano(cid)
    meta = store.load_meta(cid) or {}
    if meta.get("updating"):
        return MinimapGotoResult(False, island_id=cid, reason="map_updating")
    grid = store.motion_grid(cid)
    obj = store.load_objects(cid)
    overrides = store.load_overrides(cid)
    def matches_map(cmd: dict[str, Any]) -> bool:
        if "map_revision" not in cmd:
            return not meta.get("map_revision")
        return (str(cmd["map_revision"]), int(cmd["overrides_revision"])) == (map_revision(meta), int(overrides["revision"]))

    if from_target_file and nav_cmd is not None and not matches_map(nav_cmd):
        return MinimapGotoResult(False, island_id=cid, reason="MapChanged")
    if overrides.get("nav_blocks") or meta.get("map_source") == "game_cache" or (
        expected_map and (map_revision(meta) != expected_map or overrides["revision"] != expected_edits)
    ):
        return MinimapGotoResult(False, island_id=cid, reason="MapChanged")
    cal = store.load_calibration(cid)
    if pano is None or grid is None:
        runtime.log(f"定点寻路中止：岛屿缓存「{cid}」缺少底图或导航栅格文件。")
        return MinimapGotoResult(False, island_id=cid, reason="incomplete_cache")

    if grid.terrain is None:
        attach_terrain_from_meta(runtime, grid, meta, islands=store.root)

    planet_name = str(meta.get("planet_name") or cid)
    ph, pw = pano.shape[:2]
    res_px = int(grid.resolution_px)
    wg = WorldGrid.from_meta(meta.get("world_grid"))
    cell_m = float(wg.meters_per_cell) if wg is not None else 0.6
    px_per_m = float(res_px) / max(0.1, cell_m)
    active_trees = [t for t in (obj.trees if obj is not None else ()) if not t.removed]
    ov_rev = int(overrides.get("revision", 0) or 0)
    self_name, exclude_planet = map_identity(store.root, cal, planet_name)

    session = map_session if map_session is not None else MapViewSession()
    driver = _try_build_motion_driver(runtime) if motion_driver is None else motion_driver
    if driver is None:
        runtime.log("定点寻路中止：无法初始化游戏输入控制器。")
        return MinimapGotoResult(False, island_id=cid, reason="no_motion_driver")

    pano_cache, h_rect = _build_in_memory_pano_cache(pano, meta, store.root / "_tmp_nav", runtime)
    eff_wg = wg if wg is not None else WorldGrid(width=max(1, int(grid.shape[1])), height=max(1, int(grid.shape[0])))
    coord_mapper = IslandCoordinateMapper(
        world_grid=eff_wg,
        cell_px=float(res_px),
        elevation_provider=IslandElevationProvider(
            terrain_height=(grid.terrain.height if grid.terrain is not None else None),
            terrain_code=grid.terrain_code,
            world_grid_shape=(eff_wg.height, eff_wg.width),
        ),
        island_id=cid,
        planet_name=planet_name,
        pano_size=(pw, ph),
    )
    pub = MinimapStatePublisher(cache_root=runtime_base)
    island_dir = store.island_dir(cid)
    has_cache_layer = (island_dir / "cache_terrain.png").is_file()
    if not has_cache_layer:
        has_cache_layer = save_cache_terrain_preview(island_dir, grid) is not None
    base_layers_avail = ("scan", "cache") if has_cache_layer else ("scan",)

    def _layer_at_xy(x: float, y: float) -> int:
        if grid.terrain is None:
            return 0
        col, row = grid.world_to_cell(x, y)
        th, tw = grid.terrain.height.shape
        if 0 <= row < th and 0 <= col < tw:
            return elevation_to_layer(float(grid.terrain.height[row, col]))
        return 0

    run_id = make_run_id("goto")
    tracker = GpsTrailTracker(run_id=run_id, mode="live", tile_px=float(res_px))
    if grid.terrain is not None:
        finite_h = grid.terrain.height[np.isfinite(grid.terrain.height)]
        if finite_h.size > 0:
            tracker.set_available_layers(elevation_to_layer(float(v)) for v in np.unique(np.round(finite_h / 0.6) * 0.6))
    writer = NavEventWriter(run_id, cache_root=runtime_base, clock_ms=lambda: int(clock() * 1000))
    writer.write_manifest(NavRunManifest(
        run_id=run_id,
        case="MinimapGoto",
        mode="live",
        map_id=cid,
        map_revision=map_revision(meta),
        profile_id="16x9-legacy-goto",
    ))
    map_opens = 0
    total_walked_px = 0.0
    last_trail_xy: tuple[float, float] | None = None
    outcome_tag = "Failed"
    failure_tag: str | None = None
    reached_count = 0
    last_arrival_err_cells: float | None = None
    status = "定点寻路已停止"
    t_mono0 = clock()

    def _mono_ms() -> int:
        return max(0, int((clock() - t_mono0) * 1000.0))

    def _read_fix(reason: str, predicted_xy: tuple[float, float] | None = None) -> PlayerMapAnchor | None:
        nonlocal map_opens
        map_opens += 1
        opened = _mono_ms()
        anchor = None
        try:
            anchor = _locate_player_anchor(
                runtime, pano_cache, h_rect, session=session, self_name=self_name,
                planet_name=exclude_planet, predicted_xy=predicted_xy, coord_mapper=coord_mapper,
            )
            if anchor is not None and not (
                0 <= anchor.x < pw and 0 <= anchor.y < ph and .5 <= anchor.confidence <= 1
                and (not anchor.yaw_known or math.isfinite(anchor.yaw_deg))
            ):
                anchor = None
            return anchor
        finally:
            writer.write_map_observation(
                reason, _mono_ms() - opened, located=anchor is not None,
                heading=anchor.yaw_deg if anchor and anchor.yaw_known else None,
            )

    def _abort(code: str, message: str) -> MinimapGotoResult:
        nonlocal outcome_tag, failure_tag, status
        outcome_tag, failure_tag, status = "Failed", code, message
        runtime.log(f"[定点停止] {message}")
        return MinimapGotoResult(False, island_id=cid, reason=code, reached_targets=reached_count)

    def _record_fix(anchor: PlayerMapAnchor, reason: str, predicted_xy: tuple[float, float] | None) -> None:
        nonlocal last_trail_xy
        layer = _layer_at_xy(anchor.x, anchor.y)
        last_trail_xy = (anchor.x, anchor.y)
        tracker.record_fix(obs_xy=last_trail_xy, pred_xy=predicted_xy, layer=layer, reason=reason)
        tracker.record_predicted(anchor.x, anchor.y, layer=layer, force=True)
        pred = None
        if predicted_xy:
            x, y = predicted_xy
            pred = (x / res_px - 0.5, y / res_px - 0.5, _layer_at_xy(x, y))
        writer.write_fix_applied(
            seq=tracker.sequence, mono_ms=_mono_ms(), map_id=cid, reason=reason,
            pred_cell=pred, obs_cell=(anchor.x / res_px - 0.5, anchor.y / res_px - 0.5, layer),
            meters_per_cell=cell_m, map_opens=map_opens, score=anchor.confidence,
        )

    try:
        pub.publish(
            active=True, task_name="minimap_goto", phase="locating",
            status_text=f"正在打开 M 图定位起点 → ({tx:.0f}, {ty:.0f})",
            island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
            target_xy=(tx, ty), trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
            gps=tracker.to_gps_payload(
                coordinator_state="Anchored", motion_phase="Idle",
                map_opens=map_opens, next_anchor_reason="Start",
                base_layer_available=base_layers_avail,
            ),
            force=True,
        )
        # 轻触前进 0.16s 让角色 3D 朝向与当前第三人称相机航向瞬间对齐，使 M 图橙箭头直接代表相机航向。
        try:
            pitch_to_top_down(runtime, driver.adapter, steps=4, dy_step=180)
            driver.move(1.0, 0.0)
            runtime.sleep(0.16)
        finally:
            driver.release_all()
        runtime.sleep(0.12)

        anc0 = _read_fix("Start")
        if anc0 is None or runtime.stopped:
            return _abort("locate_failed", "未能在 M 大地图上定位角色起点。")

        pose_cfg = _build_pose_config(cal, res_px, cell_m)
        vo = VisualOdometry2D()
        pose = PoseEstimator2D(
            x=anc0.x, y=anc0.y, yaw_deg=anc0.yaw_deg, config=pose_cfg, odometry=vo, clock_fn=clock,
            metric=MetricField.from_meta({**(meta or {}), **(cal or {})}),
            yaw_known=bool(anc0.yaw_known), coord_mapper=coord_mapper,
        )
        pose.apply_map_anchor(anc0.x, anc0.y, anc0.yaw_deg, allow_online_cal=False, yaw_known=bool(anc0.yaw_known))
        _record_fix(anc0, "Start", None)
        runtime.log(
            f"[起点定位] 角色位于 px=({anc0.x:.1f},{anc0.y:.1f}) [{_cell_desc(grid, wg, anc0.x, anc0.y)}]，"
            f"朝向={anc0.yaw_deg:.1f}°（yaw_known={anc0.yaw_known}，置信度={anc0.confidence:.2f}）"
        )

        blocked_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
        edge_fail_counts: dict[tuple[tuple[int, int], tuple[int, int]], int] = {}
        hard_obs_px: list[tuple[float, float, int]] = []

        def _plan_route(goal_x: float, goal_y: float, tag: str = "路线规划") -> tuple[WeightedPath, tuple[float, float]]:
            gx_clamped = max(0.0, min(float(pw - 1), float(goal_x)))
            gy_clamped = max(0.0, min(float(ph - 1), float(goal_y)))
            path = weighted_astar_plan(
                grid, (pose.x, pose.y), (gx_clamped, gy_clamped),
                blocked_edges=blocked_edges, simplify=True, snap_radius=14,
            )
            snapped = (path.waypoints[-1].x, path.waypoints[-1].y) if path.waypoints else (gx_clamped, gy_clamped)
            cur_layer = _layer_at_xy(pose.x, pose.y)
            if not path.reachable or not path.waypoints:
                tracker.set_step_cells(())
                runtime.log(
                    f"[{tag}] 无法规划路径：起点 ({pose.x:.0f},{pose.y:.0f}) [{_cell_desc(grid, wg, pose.x, pose.y)}] "
                    f"→ 目标 ({gx_clamped:.0f},{gy_clamped:.0f}) [{_cell_desc(grid, wg, gx_clamped, gy_clamped)}] 不可达（目标在深海/障碍内或高差超限）。"
                )
                pub.publish(
                    active=True, task_name="minimap_goto", phase="unreachable",
                    status_text=f"目标不可达 ({gx_clamped:.0f}, {gy_clamped:.0f})",
                    island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
                    pose=pose.snapshot(), current_path=(), target_xy=(gx_clamped, gy_clamped),
                    trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
                    gps=tracker.to_gps_payload(
                        coordinator_state="Failed", motion_phase="Blocked", display_layer=cur_layer,
                        camera_yaw_deg=pose.yaw_deg, body_yaw_deg=pose.yaw_deg,
                        drift_cells=pose.sigma_xy / max(1.0, float(res_px)),
                        map_opens=map_opens, next_anchor_reason="Unreachable",
                        base_layer_available=base_layers_avail,
                    ),
                    force=True,
                )
                return path, snapped

            dist_m = _path_length_meters(path, px_per_m)
            jump_n = sum(1 for w in path.waypoints if w.jump)
            eta_s = dist_m / 3.4 + jump_n * 0.65
            tracker.set_step_cells([
                (float(w.x), float(w.y), _layer_at_xy(w.x, w.y))
                for w in path.waypoints if w.jump
            ])
            writer.write_plan({
                "origin": [pose.x / res_px - 0.5, pose.y / res_px - 0.5],
                "segments": [
                    {"endCol": w.x / res_px - 0.5, "endRow": w.y / res_px - 0.5}
                    for w in path.waypoints[1:] or path.waypoints
                ],
                "tag": tag,
                "map": cid,
                "waypoints": len(path.waypoints),
                "distanceM": round(dist_m, 2),
                "totalCost": round(float(path.total_cost), 2),
                "jumps": jump_n,
                "etaSeconds": round(eta_s, 2),
            })
            runtime.log(
                f"[{tag}] {planet_name} | 起点 px=({pose.x:.0f},{pose.y:.0f}) [{_cell_desc(grid, wg, pose.x, pose.y)}] "
                f"→ 终点 px=({snapped[0]:.0f},{snapped[1]:.0f}) [{_cell_desc(grid, wg, snapped[0], snapped[1])}]："
                f"共 {len(path.waypoints)} 个路点、全长 {dist_m:.1f} m、A*代价 {path.total_cost:.1f}、跳跃点 {jump_n} 处，预计 {eta_s:.1f}s"
            )
            runtime.log(f"[路线明细] {_format_waypoints_detail(path.waypoints, grid, wg)}")
            pub.publish(
                active=True, task_name="minimap_goto", phase="navigating",
                status_text=f"前往 ({snapped[0]:.0f},{snapped[1]:.0f}) · 剩余 {dist_m:.1f}m ({jump_n}跳)",
                island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
                pose=pose.snapshot(), current_path=path.waypoints, target_xy=snapped,
                trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
                gps=tracker.to_gps_payload(
                    coordinator_state="Rehearsed", motion_phase="Idle", display_layer=cur_layer,
                    camera_yaw_deg=pose.yaw_deg, body_yaw_deg=pose.yaw_deg,
                    drift_cells=pose.sigma_xy / max(1.0, float(res_px)),
                    map_opens=map_opens, next_anchor_reason="Sigma",
                    segment_index=0, segment_total=max(0, len(path.waypoints) - 1), segment_kind="Path",
                    base_layer_available=base_layers_avail,
                ),
                force=True,
            )
            return path, snapped

        cur_path, goal_xy = _plan_route(tx, ty, "路线规划")
        wp_idx = 1 if len(cur_path.waypoints) >= 2 else 0
        leg_start_t = clock()
        last_tick_t = leg_start_t
        last_poll_t = leg_start_t
        last_progress_log_t = leg_start_t
        sprint_since: float | None = None
        jumper = JumpThrottler(cooldown_s=0.55)
        stall_det = StallDetector(min_dt=0.35, threshold=1.45, max_ticks=4)
        prev_frame = runtime.capture()
        stall_det.reset(frame=prev_frame, now=leg_start_t, reset_ticks=True)
        standby_until: float | None = (clock() + max(2.0, float(standby_sec))) if not cur_path.reachable else None
        at_anchor = True
        missed_arrivals = conflicts = receipt_id = 0
        turn_total = 0.0
        check = ""

        while not runtime.stopped:
            now = clock()
            dt = max(0.01, min(0.25, now - last_tick_t))
            last_tick_t = now

            # 实时轮询小地图新点击目标：支持行走途中随时改点热重规划！
            if (now - last_poll_t) >= 0.14:
                last_poll_t = now
                latest = None if expected_map else read_minimap_nav_target(runtime_base)
                if latest is not None and int(latest["seq"]) != active_seq:
                    if (not latest["island_id"] or latest["island_id"] == cid) and matches_map(latest):
                        active_seq = int(latest["seq"])
                        tx, ty = float(latest["x"]), float(latest["y"])
                        driver.release_all()
                        missed_arrivals = conflicts = 0
                        last_arrival_err_cells = failure_tag = None
                        if standby_until is not None:
                            check = "NewTarget"
                        outcome_tag, status = "Failed", "定点寻路已停止"
                        cur_path, goal_xy = _plan_route(tx, ty, "路线重规划")
                        wp_idx = 1 if len(cur_path.waypoints) >= 2 else 0
                        leg_start_t = now
                        standby_until = (now + max(2.0, float(standby_sec))) if not cur_path.reachable else None
                        stall_det.reset(frame=prev_frame, now=now, reset_ticks=True)

            if standby_until is not None:
                driver.release_all()
                rem_wait = standby_until - now
                if rem_wait <= 0.0:
                    break
                pub.publish(
                    active=True, task_name="minimap_goto", phase="standby",
                    status_text=f"已就绪（{rem_wait:.0f}s 内继续点击小地图可立即前往新目标）",
                    island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
                    pose=pose.snapshot(), current_path=(), target_xy=goal_xy,
                    trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
                    gps=tracker.to_gps_payload(
                        coordinator_state="AtGoal" if outcome_tag == "Completed" else "Failed", motion_phase="Idle",
                        display_layer=_layer_at_xy(pose.x, pose.y),
                        camera_yaw_deg=pose.yaw_deg, body_yaw_deg=pose.yaw_deg,
                        drift_cells=pose.sigma_xy / max(1.0, float(res_px)),
                        map_opens=map_opens, next_anchor_reason="Standby",
                        base_layer_available=base_layers_avail,
                    ),
                )
                runtime.sleep(0.12)
                continue

            if (now - leg_start_t) > float(max_leg_sec):
                driver.release_all()
                runtime.log(f"[定点超时] 单段寻路超过 {max_leg_sec:.0f}s，停止当前目标并进入待命。")
                failure_tag = "LegTimeout"
                standby_until = now + min(10.0, max(0.0, float(standby_sec)))
                continue

            wps = cur_path.waypoints
            dist_goal = math.hypot(goal_xy[0] - pose.x, goal_xy[1] - pose.y)
            goal_tol = max(16.0, res_px * 0.78)
            if not wps or wp_idx >= len(wps):
                return _abort("RouteExhausted", "路线已用尽，当前位置还未到达终点。")
            if dist_goal <= goal_tol and not at_anchor:
                check = "Arrival"
            if check:
                driver.release_all()
                runtime.sleep(0.12)
                reason, check = check, ""
                pose.mark_reprobe_attempt(now_sec=clock())
                pred = (pose.x, pose.y)
                observed = _read_fix(reason, pred)
                if runtime.stopped:
                    raise TaskStopped("任务已停止")
                if observed is None:
                    if reason == "Arrival":
                        return _abort("ArrivalUnconfirmed", "预计到达，松键后未能复核当前位置。")
                    return _abort("AnchorUnavailable", "复核位置失败，已停止移动。")
                _record_fix(observed, reason, pred)
                dist_goal = math.dist(goal_xy, (observed.x, observed.y))
                yaw_delta = _angle_diff_deg(pose.yaw_deg, observed.yaw_deg) if observed.yaw_known else None
                if dist_goal > goal_tol:
                    if yaw_delta is None:
                        return _abort("HeadingUnconfirmed", "方向未确认，已停止移动。")
                    if reason == "Arrival":
                        missed_arrivals += 1
                        if missed_arrivals > 2:
                            return _abort("ArrivalUnconfirmed", "终点复核仍在目标范围外，已停止移动。")
                    conflicts = conflicts + 1 if abs(yaw_delta) > 35 else 0
                    if conflicts >= 2:
                        return _abort("HeadingUnconfirmed", "连续两次实测航向与转向指令冲突，已停止移动。")
                pose.apply_map_anchor(
                    observed.x, observed.y, observed.yaw_deg, now_sec=clock(), yaw_known=observed.yaw_known,
                    verified_heading=pano_cache.uses_max_zoom and observed.yaw_known,
                    allow_online_cal=yaw_delta is not None and abs(yaw_delta) <= 35 and reason != "Turn",
                )
                if pose.last_online_cal_updated:
                    cal.update(pose.calibration_dict())
                    try:
                        store.save_calibration(cid, cal)
                    except OSError:
                        pass
                runtime.log(
                    f"[闭环纠偏] 原因={reason}，实测=({observed.x:.0f},{observed.y:.0f})，"
                    f"方向差={round(yaw_delta, 1) if yaw_delta is not None else '未知'}，剩余={dist_goal / px_per_m:.2f} m"
                )
                at_anchor = True
                turn_total = 0.0
                sprint_since = None
                if dist_goal > goal_tol:
                    cur_path, goal_xy = _plan_route(tx, ty, "纠偏重规划")
                    wp_idx = 1 if len(cur_path.waypoints) >= 2 else 0
                    if not cur_path.reachable:
                        standby_until = clock() + max(2.0, float(standby_sec))
                prev_frame = runtime.capture()
                last_tick_t = clock()
                stall_det.reset(frame=prev_frame, now=last_tick_t, reset_ticks=True)
                continue
            if dist_goal <= goal_tol:
                driver.release_all()
                reached_count += 1
                elapsed_leg = now - leg_start_t
                last_arrival_err_cells = dist_goal / max(1.0, float(res_px))
                outcome_tag, status = "Completed", "定点到达（位置已复核）"
                arr_layer = _layer_at_xy(pose.x, pose.y)
                tracker.record_predicted(pose.x, pose.y, layer=arr_layer, force=True)
                writer.write_state_change(
                    tracker.sequence, _mono_ms(), "Travelling", "AtGoal",
                    f"err_m={dist_goal / px_per_m:.2f},elapsed_s={elapsed_leg:.1f}",
                )
                runtime.log(
                    f"[定点到达] 已抵达目标 px=({goal_xy[0]:.0f},{goal_xy[1]:.0f}) [{_cell_desc(grid, wg, goal_xy[0], goal_xy[1])}]，"
                    f"松键后实测位置=({pose.x:.0f},{pose.y:.0f})，误差={dist_goal / px_per_m:.2f} m，耗时={elapsed_leg:.1f}s。"
                )
                if float(standby_sec) <= 0.0:
                    return MinimapGotoResult(True, island_id=cid, reached_targets=reached_count, final_xy=(pose.x, pose.y), reason="arrived")
                standby_until = now + float(standby_sec)
                pub.publish(
                    active=True, task_name="minimap_goto", phase="arrived",
                    status_text=f"已到达 ({goal_xy[0]:.0f},{goal_xy[1]:.0f}) · 点击小地图可继续导航",
                    island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
                    pose=pose.snapshot(), current_path=(), target_xy=goal_xy,
                    trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
                    gps=tracker.to_gps_payload(
                        coordinator_state="AtGoal", motion_phase="Idle", display_layer=arr_layer,
                        camera_yaw_deg=pose.yaw_deg, body_yaw_deg=pose.yaw_deg,
                        drift_cells=pose.sigma_xy / max(1.0, float(res_px)),
                        map_opens=map_opens, next_anchor_reason="None",
                        base_layer_available=base_layers_avail,
                    ),
                    force=True,
                )
                continue

            if not pose.yaw_known:
                return _abort("HeadingUnconfirmed", "未能确认玩家朝向，已停止移动。")

            # 推进已跨过的中间路点。
            wp_tol = max(18.0, res_px * 0.92)
            while wp_idx < len(wps) - 1 and math.hypot(wps[wp_idx].x - pose.x, wps[wp_idx].y - pose.y) <= wp_tol:
                wp_idx += 1

            wp = wps[wp_idx]
            prev_wp = wps[max(0, wp_idx - 1)]
            dist_wp = math.hypot(wp.x - pose.x, wp.y - pose.y)
            target_yaw = _bearing_deg(pose.x, pose.y, wp.x, wp.y)
            yaw_err = _angle_diff_deg(pose.yaw_deg, target_yaw)

            dpp = max(0.03, float(pose.config.deg_per_mouse_px))
            turn_dx = 0
            if abs(yaw_err) >= 2.2:
                gain = 0.72 if abs(yaw_err) > 28.0 else 0.50
                turn_dx = int(max(-190, min(190, round((yaw_err / dpp) * gain))))

            pose.unlock_camera()
            if turn_dx:
                # Stop the previous forward hold before turning away from it.
                if abs(yaw_err) > 15:
                    driver.move(0.0, 0.0)
                receipt_id += 1
                sent = False
                try:
                    sent = driver.turn(turn_dx, 0) is not False
                finally:
                    writer.write_turn(
                        seq=tracker.sequence, mono_ms=_mono_ms(), receipt_id=receipt_id,
                        requested_deg=turn_dx * dpp, before_deg=pose.yaw_deg,
                        sent_dx=(turn_dx,) if sent else (), net_dx=turn_dx if sent else 0,
                        scope="MinimapGoto", completed=sent,
                    )
                if not sent:
                    return _abort("TurnRejected", "转向输入未被接受，已停止移动。")
                turn_total += abs(turn_dx * dpp)
            # The map shows the body, not a stationary camera. After a large
            # turn, align the body briefly without sprinting, then re-observe.
            align = turn_total >= 35
            fwd_cmd = 1.0 if abs(yaw_err) <= (8 if align else 15) else 0.0
            at_anchor = False
            need_jump_here = (
                (bool(getattr(prev_wp, "jump", False)) and math.hypot(pose.x - prev_wp.x, pose.y - prev_wp.y) <= res_px * 1.5)
                or (bool(wp.jump) and dist_wp <= res_px * 1.45)
            )
            want_sprint = (
                fwd_cmd > 0.5
                and not align
                and not conflicts
                and abs(yaw_err) <= 10.0
                and dist_goal >= res_px * 3.5
                and not need_jump_here
            )

            cur_frame = runtime.capture()
            driver.set_sprint(want_sprint, frame=cur_frame, now=now)
            sprinting_now = driver.sprint_controller.is_active(cur_frame) if cur_frame is not None else False
            if sprinting_now:
                sprint_since = now if sprint_since is None else sprint_since
            else:
                sprint_since = None

            driver.move(fwd_cmd, 0.0)
            if fwd_cmd > 0.5 and not align and (need_jump_here or (cur_frame is not None and has_jump_prompt(
                cur_frame, horizontal_scale=getattr(runtime, "capture_horizontal_scale", 1.0)
            ))):
                jump_b = (getattr(driver.adapter, "bindings", {}) or {}).get("jump")
                jumper.try_jump(driver.adapter, jump_b, now=now)
            if align and fwd_cmd:
                # Press forward for one short interval, independent of frame rate.
                runtime.sleep(0.16)
                driver.release_all()
                dt = 0.16
                check = "Turn"

            pose.predict_motion(
                dt, move_forward=fwd_cmd, move_right=0.0, sprinting=sprinting_now,
                dx_mouse=float(turn_dx), sprint_age_s=(None if sprint_since is None else (now - sprint_since)),
            )
            if turn_dx == 0:
                pose.lock_camera(True)
            pose.observe_visual_frame(
                cur_frame, dt, horizontal_scale=getattr(runtime, "capture_horizontal_scale", 1.0),
            )

            stalled = False
            if fwd_cmd > 0.5 and not align and cur_frame is not None:
                stalled, mot = stall_det.update_frame(cur_frame, now, scene_motion)
                if mot is not None and mot < 1.6 and jumper.can_jump(now):
                    # 碰到小台阶时先尝试一次起跳脱困。
                    jump_b = (getattr(driver.adapter, "bindings", {}) or {}).get("jump")
                    jumper.try_jump(driver.adapter, jump_b, now=now)
            else:
                stall_det.clear_frame()
            prev_frame = cur_frame

            rem_m = _remaining_meters(pose.x, pose.y, wps, wp_idx, px_per_m)
            rem_jumps = sum(1 for w in wps[max(0, wp_idx - 1):] if w.jump)
            cur_layer = _layer_at_xy(pose.x, pose.y)
            if last_trail_xy is not None:
                total_walked_px += math.hypot(pose.x - last_trail_xy[0], pose.y - last_trail_xy[1])
            last_trail_xy = (float(pose.x), float(pose.y))
            tracker.record_predicted(pose.x, pose.y, layer=cur_layer)
            writer.record_prediction(pose.x / res_px - 0.5, pose.y / res_px - 0.5)
            m_phase = (
                "Blocked" if stalled else
                "Jumping" if need_jump_here else
                "Turning" if abs(yaw_err) > 25.0 else
                "Moving" if fwd_cmd > 0.5 else "Idle"
            )
            pub.publish(
                active=True, task_name="minimap_goto", phase="navigating",
                status_text=f"路点 {wp_idx + 1}/{len(wps)} · 剩余 {rem_m:.1f}m ({rem_jumps}跳)",
                island_id=cid, planet_name=planet_name, pano_w=pw, pano_h=ph, tile_px=float(res_px),
                pose=pose.snapshot(), current_path=wps[max(0, wp_idx - 1):], target_xy=goal_xy,
                trees=active_trees, overrides_revision=ov_rev, map_revision=map_revision(meta),
                gps=tracker.to_gps_payload(
                    coordinator_state="Travelling", motion_phase=m_phase, display_layer=cur_layer,
                    camera_yaw_deg=pose.yaw_deg, body_yaw_deg=pose.yaw_deg,
                    drift_cells=pose.sigma_xy / max(1.0, float(res_px)),
                    map_opens=map_opens, next_anchor_reason="Sigma",
                    segment_index=wp_idx, segment_total=max(1, len(wps) - 1),
                    segment_kind="Jump" if need_jump_here else "Walk",
                    base_layer_available=base_layers_avail,
                ),
            )
            if (now - last_progress_log_t) >= 2.0:
                last_progress_log_t = now
                runtime.log(
                    f"[寻路进度] 当前 px=({pose.x:.0f},{pose.y:.0f}) [{_cell_desc(grid, wg, pose.x, pose.y)}], "
                    f"航向={pose.yaw_deg:.0f}° → 路点 #{wp_idx}/{len(wps) - 1} ({wp.x:.0f},{wp.y:.0f})，剩余 {rem_m:.1f} m"
                )

            reprobe_dec = pose.should_reprobe_map(now_sec=now, hard_stalled=stalled)
            if check:
                continue
            if reprobe_dec.should_reprobe and fwd_cmd:
                driver.release_all()
                if stalled:
                    u_cell = grid.world_to_cell(prev_wp.x, prev_wp.y)
                    v_cell = grid.world_to_cell(wp.x, wp.y)
                    if u_cell != v_cell:
                        edge_key = (u_cell, v_cell)
                        edge_fail_counts[edge_key] = edge_fail_counts.get(edge_key, 0) + 1
                        if edge_fail_counts[edge_key] >= 2:
                            blocked_edges.add(edge_key)
                            obs_layer = _layer_at_xy(wp.x, wp.y)
                            hard_obs_px.append((float(wp.x), float(wp.y), obs_layer))
                            tracker.set_obstacles(hard=hard_obs_px)
                            writer.write_recovery(
                                seq=tracker.sequence, mono_ms=_mono_ms(), flow_state="Stuck",
                                action="BlockEdgeAndReplan", reason=f"{u_cell}->{v_cell}",
                                contact_cell=(v_cell[0], v_cell[1], obs_layer),
                            )
                            runtime.log(f"[闭环避障] 边 {u_cell}→{v_cell} 连续受阻，已临时封边绕行。")
                check = "Recovery" if stalled else str(reprobe_dec.reason or "LongDistance")
                continue

            runtime.sleep(0.055)

        if runtime.stopped:
            raise TaskStopped("任务已停止")
        if outcome_tag != "Completed":
            if failure_tag == "LegTimeout":
                return _abort("LegTimeout", "当前目标寻路超时。")
            return _abort("NoPath", "当前目标不可达。")
        return MinimapGotoResult(True, island_id=cid, reached_targets=reached_count, final_xy=(pose.x, pose.y), reason="ok")
    except TaskStopped:
        outcome_tag = "Cancelled"
        failure_tag = "Cancelled"
        raise
    finally:
        stop_ms = _mono_ms()
        released = False
        try:
            driver.release_all()
            released = True
        finally:
            owned_keys = len(getattr(driver.adapter, "held", ()))
            owned_buttons = len(getattr(driver.adapter, "buttons", ()))
            release_fault = not released or owned_keys or owned_buttons
            if release_fault:
                outcome_tag = failure_tag = "ReleaseFault"
                status = "未能确认输入已释放"
            writer.write_stopped(
                seq=tracker.sequence, stop_at_ms=stop_ms, release_at_ms=_mono_ms(),
                owned_keys=owned_keys, owned_buttons=owned_buttons, in_flight=0, reason=failure_tag or outcome_tag,
            )
            writer.write_summary(
                outcome=outcome_tag, failure_code=failure_tag,
                map_opens=map_opens, completed_goals=reached_count, owned_keys=owned_keys, owned_buttons=owned_buttons,
                arrival_error_cells=last_arrival_err_cells,
                total_distance_m=total_walked_px / max(1e-3, px_per_m),
            )
            writer.close()
            pub.close(phase="idle", status_text=f"{planet_name} ({status})")
        if release_fault:
            raise RuntimeError("ReleaseFault")


@agent_action("maapetit.minimap_goto")
class MinimapGotoAction(CustomAction):
    """小地图点击定点寻路测试 CustomAction。"""

    def run(self, context, argv):
        params = parse_custom_param(getattr(argv, "custom_action_param", None), "小地图定点寻路参数")
        raw_x, raw_y = params.get("target_x"), params.get("target_y")
        tx = float(raw_x) if raw_x not in (None, "") else None
        ty = float(raw_y) if raw_y not in (None, "") else None
        standby = float(params.get("standby_sec", 25.0) if params.get("standby_sec") not in (None, "") else 25.0)
        runtime = Runtime(context, island_map=True)
        runtime.capture()
        return run_minimap_goto(
            runtime,
            island_id=str(params.get("island_id") or ""),
            target_x=tx,
            target_y=ty,
            standby_sec=standby,
            expected_map=str(params.get("map_revision") or ""),
            expected_edits=params.get("overrides_revision"),
        ).succeeded


__all__ = ["MinimapGotoAction", "MinimapGotoResult", "run_minimap_goto"]
