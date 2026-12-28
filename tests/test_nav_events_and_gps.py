"""离线验证 Phase 1 GPS 轨迹追踪、结构化事件落盘、缓存地形底图渲染与 minimap_bridge 增量字段。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from maapetit.agent.navigation.jump_edges import HeightTerrain
from maapetit.agent.navigation.minimap_bridge import MinimapStatePublisher
from maapetit.agent.navigation.nav_events import (
    GpsTrailTracker,
    NavEventWriter,
    NavRunManifest,
    elevation_to_layer,
    render_cache_terrain_image,
    save_cache_terrain_preview,
)
from maapetit.agent.navigation.terrain_cost import TERRAIN_BRIDGE, TERRAIN_FLAT, TERRAIN_WATER_DEEP
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid


def test_gps_trail_tracker_debounce_cap_and_discrete_fixes() -> None:
    tracker = GpsTrailTracker(run_id="run_test", tile_px=16.0, min_step_cells=0.25, max_trail_points=5, max_observed_fixes=3)
    assert tracker.record_predicted(10.0, 20.0, layer=0, force=True)
    # 2px < 0.25 * 16 = 4px，被去抖跳过
    assert not tracker.record_predicted(12.0, 20.0, layer=0)
    # 换层即使位置接近也记录
    assert tracker.record_predicted(12.0, 20.0, layer=1)
    for idx in range(10):
        tracker.record_predicted(30.0 + idx * 10.0, 20.0, layer=1)
    assert len(tracker.predicted_trail) == 5

    for idx in range(5):
        tracker.record_fix(
            obs_xy=(100.0 + idx * 16.0, 50.0),
            pred_xy=(98.0 + idx * 16.0, 50.0),
            layer=1,
            reason="LongDistance",
        )
    assert len(tracker.observed_fixes) == 3
    assert tracker.observed_fixes[-1].error_cells == 2.0 / 16.0

    payload = tracker.to_gps_payload(
        coordinator_state="Travelling",
        motion_phase="Moving",
        display_layer=1,
        camera_yaw_deg=0.0,
        body_yaw_deg=90.0,
        drift_cells=0.35,
        map_opens=2,
    )
    assert payload["run_id"] == "run_test"
    assert len(payload["predicted_trail"]) == 5
    assert len(payload["observed_fixes"]) == 3
    assert payload["map_opens"] == 2


def test_nav_event_writer_writes_all_files_and_prunes_old_runs(tmp_path: Path) -> None:
    runs_root = tmp_path / "runs"
    for i in range(4):
        d = runs_root / f"old_{i}"
        d.mkdir(parents=True)
        (d / "summary.json").write_text("{}", encoding="utf-8")

    with NavEventWriter("active_run", diagnostics_root=runs_root, max_retained_runs=3) as writer:
        writer.write_manifest(NavRunManifest(run_id="active_run", case="NavV2Goto", mode="live", map_id="island_1"))
        writer.write_plan({"segments": 3, "totalSeconds": 12.5})
        writer.write_state_change(1, 100, "Idle", "Anchored")
        writer.write_fix_applied(
            seq=2, mono_ms=200, map_id="island_1", reason="Start",
            pred_cell=(10.0, 10.0, 0), obs_cell=(10.3, 10.4, 0),
            meters_per_cell=0.6, map_opens=1, score=0.92,
        )
        writer.write_turn(
            seq=3, mono_ms=300, receipt_id=1, requested_deg=90.0, before_deg=0.0,
            sent_dx=[50, 50], net_dx=100, scope="Turn", completed=True,
        )
        writer.write_jump(
            seq=4, mono_ms=400, step_index=1, prompt_score=0.88,
            down_ms=360, up_ms=410, disappeared=True, relit=False, target_layer=1, map_opens=1,
        )
        writer.write_recovery(
            seq=5, mono_ms=500, flow_state="WallStop", action="RetreatAndReplan",
            reason="Blocked", contact_cell=(12, 10, 1), retreat_cell=(11, 10, 1), overlay_version=2,
        )
        writer.write_segment_done(
            seq=6, mono_ms=600, segment_index=0, kind="Axis", distance_m=6.0,
            col=11.0, row=10.0, layer=1, drift_cells=0.25, camera_deg=0.0, body_deg=90.0, map_opens=1,
        )
        writer.write_stopped(
            seq=7, stop_at_ms=650, release_at_ms=660, owned_keys=0, owned_buttons=0, in_flight=0, reason="Completed",
        )
        summary = writer.write_summary(
            outcome="Completed", map_opens=1, completed_goals=1, arrival_error_cells=0.2,
        )

    assert not writer.diagnostics_incomplete
    assert summary.total_distance_m == 6.0
    assert summary.fix_count == 1
    assert summary.turn_count == 1
    assert summary.jump_count == 1
    assert summary.recovery_count == 1
    assert summary.max_error_cells is not None and abs(summary.max_error_cells - 0.5) < 1e-3

    run_dir = runs_root / "active_run"
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "plan.json").is_file()
    assert (run_dir / "summary.json").is_file()
    lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 8
    assert json.loads(lines[0])["plan"] == {"segments": 3, "totalSeconds": 12.5}
    assert [json.loads(line)["event"] for line in lines] == [
        "Plan", "StateChanged", "FixApplied", "Turn", "Jump", "Recovery", "SegmentDone", "Stopped",
    ]
    # 轮转后目录总数不超过 3
    remaining_dirs = [d for d in runs_root.iterdir() if d.is_dir()]
    assert len(remaining_dirs) <= 3
    assert run_dir in remaining_dirs


def test_minimap_bridge_preserves_gps_trail_on_close(tmp_path: Path) -> None:
    tracker = GpsTrailTracker(run_id="r1", tile_px=16.0)
    tracker.record_predicted(20.0, 30.0, layer=0, force=True)
    tracker.record_predicted(40.0, 30.0, layer=0, force=True)
    tracker.record_fix(obs_xy=(41.0, 31.0), pred_xy=(40.0, 30.0), layer=0, reason="LongDistance")

    with MinimapStatePublisher(cache_root=tmp_path) as pub:
        pub.publish(
            active=True,
            task_name="minimap_goto",
            phase="navigating",
            island_id="isl_1",
            pano_w=512,
            pano_h=512,
            tile_px=16.0,
            gps=tracker.to_gps_payload(coordinator_state="Travelling", motion_phase="Moving"),
            force=True,
        )
    data = json.loads((tmp_path / "runtime" / "minimap_state.json").read_text(encoding="utf-8"))
    assert data["active"] is False
    assert data["gps"]["coordinator_state"] == "Idle"
    assert len(data["gps"]["predicted_trail"]) == 2
    assert len(data["gps"]["observed_fixes"]) == 1


def test_render_and_save_cache_terrain_preview(tmp_path: Path) -> None:
    cost = np.ones((16, 20), dtype=np.float32)
    cost[0:3, :] = np.inf
    tcode = np.full((16, 20), TERRAIN_FLAT, dtype=np.uint8)
    tcode[0:3, :] = TERRAIN_WATER_DEEP
    tcode[5, 8:12] = TERRAIN_BRIDGE
    jump = np.zeros((16, 20), dtype=np.uint8)
    jump[8, 10] = 1
    height = np.zeros((16, 20), dtype=np.float32)
    height[10:, :] = 0.6
    grid = WeightedTraversableGrid(
        cost=cost, jump_mask=jump, terrain_code=tcode, resolution_px=16,
        terrain=HeightTerrain(height=height, cell_meters=0.6),
    )
    img = render_cache_terrain_image(grid, max_side_px=320)
    assert img.ndim == 3 and img.shape[2] == 3
    assert img.shape[0] >= 16 and img.shape[1] >= 20
    out = save_cache_terrain_preview(tmp_path, grid)
    assert out is not None and out.is_file()
    assert elevation_to_layer(0.6) == 1
    assert elevation_to_layer(None) == 0
