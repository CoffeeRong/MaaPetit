"""Phase 2 离线单元测试：Navigation V2 运动学、数字孪生、分段编译预演、AnchorPolicy、动态障碍与碰撞分类。"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
from maapetit.agent.navigation.v2_contracts import (
    CellId,
    CollisionState,
    FixReason,
    GridPoint,
    GridSpec,
    GroundFlowObservation,
    KeyMask,
    MotionEvent,
    MotionEventKind,
    MotionPhase,
    NavGoal,
    NavPlanError,
    PositionFix,
    RecoveryAction,
    RoutePolicy,
    RouteRequest,
    SegmentKind,
    Suppression,
    TravelMode,
    TwinFrame,
    TwinState,
    build_nav_grid_from_weighted,
)
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid
from maapetit.agent.next.l2.nav_perception import (
    CollisionClassifier,
    CollisionClassifierOptions,
    GroundFlowEstimator,
    MapPanOdometry,
    RescueDialogReader,
)
from maapetit.agent.next.l3.nav_twin import MotionModel, MotionProfile, NavigationDigitalTwin
from maapetit.agent.next.l4.nav_planner import (
    AnchorPolicy,
    RecoveryPolicy,
    RoutePreRehearsalPlanner,
    SessionObstacleOverlay,
)


def _make_sample_grid(*, with_double_step: bool = False) -> WeightedTraversableGrid:
    gh, gw = 12, 16
    cost = np.ones((gh, gw), dtype=np.float32)
    tcode = np.full((gh, gw), TERRAIN_FLAT, dtype=np.uint8)
    jump = np.zeros((gh, gw), dtype=np.uint8)
    height = np.zeros((gh, gw), dtype=np.float32)
    by_src: dict[int, tuple[tuple[int, float, int], ...]] = {}
    edges: set[tuple[int, int]] = set()
    if with_double_step:
        # col 6..7 为 1 层 (0.6m)，col 8..15 为 2 层 (1.2m)
        height[:, 6:8] = 0.6
        height[:, 8:] = 1.2
        jump[5, 5] = 1
        jump[5, 6] = 1
        u1 = 5 * gw + 5
        v1 = 5 * gw + 6
        u2 = 5 * gw + 6
        v2 = 5 * gw + 8
        # 用连续相邻格 (5,5)->(6,5)->(7,5) 演示同向双台阶合并
        height[:, 6] = 0.6
        height[:, 7:] = 1.2
        v1 = 5 * gw + 6
        u2 = 5 * gw + 6
        v2 = 5 * gw + 7
        by_src[u1] = ((v1, 1.0, 0),)
        by_src[u2] = ((v2, 1.0, 0),)
        edges.update({(u1, v1), (u2, v2)})
    jt = JumpTable(by_src=by_src, edges=frozenset(edges), kinds={"up": len(edges)}) if edges else None
    return WeightedTraversableGrid(
        cost=cost,
        jump_mask=jump,
        terrain_code=tcode,
        resolution_px=16,
        terrain=HeightTerrain(height=height, cell_meters=0.6, jumps=jt),
    )


def test_motion_model_and_digital_twin_forward_and_fix() -> None:
    wgrid = _make_sample_grid()
    nav_grid = build_nav_grid_from_weighted(wgrid, map_id="m1")
    profile = MotionProfile()
    init = TwinFrame(
        seq=0,
        mono_ms=0,
        state=TwinState(2.0, 5.0, 0, 0.0, 0.0, 90.0, 0.0, KeyMask.NONE, 0.0, 0.0),
        phase=MotionPhase.IDLE,
    )
    twin = NavigationDigitalTwin(nav_grid, profile, init)

    # 正北相机下按 D（东向）走 1 秒：col 应正向增加 walk_mps / 0.6 格
    twin.apply(MotionEvent(1, 0, MotionEventKind.DOWN, KeyMask.D))
    assert twin.current.phase is MotionPhase.MOVING
    twin.apply(MotionEvent(2, 1000, MotionEventKind.UP, KeyMask.D, dt_seconds=1.0))
    assert twin.current.phase is MotionPhase.IDLE
    expected_col = 2.0 + profile.walk_mps / 0.6
    assert abs(twin.current.state.col - expected_col) < 0.05
    assert twin.current.state.estimated_drift_cells > 0.0

    # 观测锚点修正应将漂移重置为观测误差
    fix = PositionFix(
        point=GridPoint(6.5, 5.1), layer=0, elevation_m=0.0, body_yaw_deg=90.0,
        error_cells=0.18, score=0.95, captured_ms=1200, reason=FixReason.LONG_DISTANCE,
    )
    twin.apply(MotionEvent(3, 1200, MotionEventKind.FIX, fix=fix))
    assert abs(twin.current.state.col - 6.5) < 1e-6
    assert abs(twin.current.state.estimated_drift_cells - 0.18) < 1e-6


def test_rehearsal_planner_compiles_segments_and_double_step() -> None:
    wgrid = _make_sample_grid(with_double_step=True)
    nav_grid = build_nav_grid_from_weighted(wgrid, map_id="m_step")
    overlay = SessionObstacleOverlay(nav_grid)
    planner = RoutePreRehearsalPlanner(MotionProfile())
    start = TwinFrame(
        seq=0,
        mono_ms=0,
        state=TwinState(2.0, 5.0, 0, 0.0, 0.0, 90.0, 0.0, KeyMask.NONE, 0.0, 0.0),
        phase=MotionPhase.IDLE,
    )
    goal = NavGoal(cell=CellId(10, 5, 2), tolerance_cells=0.75, key_target=True)
    plan = planner.rehearse(nav_grid, overlay.snapshot(), RouteRequest(start=start, goals=(goal,)))

    assert plan.segments
    assert len(plan.trajectory) >= 2
    assert any(seg.kind is SegmentKind.DOUBLE_STEP for seg in plan.segments)
    end_pose = plan.segments[-1].expected_end
    assert int(round(end_pose.col)) == 10
    assert end_pose.layer == 2


def test_anchor_policy_enforces_suppression_and_distance_gate() -> None:
    policy = AnchorPolicy(uses_map=True, threshold_meters=10.0, anchored=False)
    # 跳跃抑制期间严禁签发许可
    assert policy.evaluate(5.0, safe_stop=False, suppressed=Suppression.SINGLE_STEP) is None
    assert policy.evaluate(0.0, safe_stop=True, suppressed=Suppression.CAMERA_TRANSACTION) is None
    # 安全停稳后签发 Start 许可
    p0 = policy.evaluate(0.0, safe_stop=True)
    assert p0 is not None and p0.reason is FixReason.START
    policy.map_opened(p0)
    policy.complete(p0, accepted=True)
    assert policy.map_opens == 1

    # 8m < 10m 不触发
    assert policy.evaluate(8.0, safe_stop=True) is None
    # 再走 3m 达 11m >= 10m 触发 LongDistance
    p1 = policy.evaluate(3.0, safe_stop=True)
    assert p1 is not None and p1.reason is FixReason.LONG_DISTANCE
    policy.map_opened(p1)
    policy.complete(p1, accepted=True)
    assert policy.map_opens == 2
    assert policy.distance_m == 0.0


def test_session_obstacle_overlay_persists_hard_blocks_and_reroutes(tmp_path: Path) -> None:
    wgrid = _make_sample_grid()
    nav_grid = build_nav_grid_from_weighted(wgrid, map_id="m_obs")
    persist = tmp_path / "learned_obstacles.json"
    overlay = SessionObstacleOverlay(nav_grid, persistence_path=persist, confirmation_count=2)

    blocker = CellId(5, 5, 0)
    # 首次碰撞记为软障碍
    v1 = overlay.report_contact(blocker)
    assert blocker not in v1.blocked
    assert blocker in v1.risk_seconds
    # 二次确认升级为硬障碍并持久化
    v2 = overlay.report_contact(blocker)
    assert blocker in v2.blocked
    assert persist.is_file()

    # 新会话可自动重载持久化硬障碍
    reloaded = SessionObstacleOverlay(nav_grid, persistence_path=persist, confirmation_count=2)
    assert blocker in reloaded.snapshot().blocked
    updated = build_nav_grid_from_weighted(wgrid, map_id="m_obs", map_revision="next")
    assert blocker not in SessionObstacleOverlay(updated, persistence_path=persist).snapshot().blocked
    other = build_nav_grid_from_weighted(wgrid, map_id="another")
    assert blocker not in SessionObstacleOverlay(other, persistence_path=persist).snapshot().blocked

    planner = RoutePreRehearsalPlanner(MotionProfile())
    start = TwinFrame(0, 0, TwinState(2.0, 5.0, 0, 0.0, 0.0, 90.0, 0.0, KeyMask.NONE, 0.0), MotionPhase.IDLE)
    plan = planner.rehearse(nav_grid, reloaded.snapshot(), RouteRequest(start=start, goals=(NavGoal(CellId(8, 5, 0)),)))
    visited = {cell for seg in plan.segments for cell in seg.traversed_cells()}
    assert blocker not in visited


def test_collision_classifier_distinguishes_free_slide_wallstop_and_stuck() -> None:
    clf = CollisionClassifier(CollisionClassifierOptions(startup_grace_seconds=0.3, min_low_flow_samples=3, min_slide_samples=2, stuck_sample_threshold=6))
    # 启动宽限期内返回 Unknown
    a0 = clf.observe(GroundFlowObservation(True, 0.08, 0.0, 0.1, 4), elapsed_moving_seconds=0.1)
    assert a0.state is CollisionState.UNKNOWN and a0.camera_yaw_delta_deg == 0.0
    # 正常巡航
    a1 = clf.observe(GroundFlowObservation(True, 0.08, 0.002, 0.1, 4), elapsed_moving_seconds=0.5)
    assert a1.state is CollisionState.FREE
    # 低前向 + 同向侧向流 → SLIDE
    clf.observe(GroundFlowObservation(True, 0.004, 0.03, 0.1, 4), elapsed_moving_seconds=0.6)
    a_slide = clf.observe(GroundFlowObservation(True, 0.004, 0.03, 0.1, 4), elapsed_moving_seconds=0.7)
    assert a_slide.state is CollisionState.SLIDE
    # 连续纯低前向 → WALL_STOP → STUCK
    clf.reset()
    clf.observe(GroundFlowObservation(True, 0.08, 0.0, 0.1, 4), elapsed_moving_seconds=0.2)
    states = [
        clf.observe(GroundFlowObservation(True, 0.001, 0.0, 0.1, 4), elapsed_moving_seconds=0.4 + i * 0.1).state
        for i in range(6)
    ]
    assert CollisionState.WALL_STOP in states
    assert states[-1] is CollisionState.STUCK


def test_ground_flow_estimator_measures_shifted_texture_and_map_pan_odometry() -> None:
    rng = np.random.default_rng(7)
    base = rng.integers(30, 220, size=(360, 640, 3), dtype=np.uint8)
    shifted = np.roll(base, shift=12, axis=0)  # 画面整体下移 +12px，对应按 W 向前走
    est = GroundFlowEstimator()
    obs0 = est.observe(base, dt_seconds=0.1, move_keys=KeyMask.W)
    assert not obs0.is_known
    obs1 = est.observe(shifted, dt_seconds=0.1, move_keys=KeyMask.W)
    assert obs1.is_known and obs1.valid_blocks >= 2
    assert obs1.forward_norm_per_sec > 0.1
    assert abs(obs1.lateral_norm_per_sec) < 0.05

    odo = MapPanOdometry(GridSpec(width=208, height=144))
    odo.record_pan(KeyMask.D | KeyMask.S, 120, is_max_zoom=False)
    bounds = odo.build_search_bounds(0.65, 0.60, is_max_zoom=False)
    assert "E" in bounds.quadrant_tag and "S" in bounds.quadrant_tag
    assert bounds.min_col > 60.0 and bounds.min_row > 40.0

    assert RescueDialogReader.classify_text("脱离卡死功能冷却中，请稍后再试").value == "Cooling"
    assert RescueDialogReader.classify_text("是否返回入口位置").value == "Entrance"
    assert RescueDialogReader.classify_text("传送至附近安全位置").value == "Nearby"


def test_recovery_policy_escalates_to_unstuck_and_aborts() -> None:
    wgrid = _make_sample_grid()
    nav_grid = build_nav_grid_from_weighted(wgrid, map_id="m_rec")
    overlay = SessionObstacleOverlay(nav_grid)
    policy = RecoveryPolicy(max_leg_recoveries=4, max_rescues_per_leg=1)
    stuck = CollisionClassifier().observe(GroundFlowObservation(False, 0.0, 0.0, 0.1, 0), elapsed_moving_seconds=1.0)
    from dataclasses import replace as dc_replace
    stuck_state = dc_replace(stuck, state=CollisionState.STUCK)

    d1 = policy.decide(nav_grid, stuck_state, contact_cell=CellId(5, 5, 0), recent_verified=[CellId(4, 5, 0)], overlay=overlay, supports_rescue=True)
    assert d1.action is RecoveryAction.RETREAT_AND_REPLAN and d1.retreat_cell == CellId(4, 5, 0)
    d2 = policy.decide(nav_grid, stuck_state, contact_cell=CellId(5, 5, 0), recent_verified=[CellId(4, 5, 0)], overlay=overlay, supports_rescue=True)
    assert d2.action is RecoveryAction.RETREAT_AND_REPLAN
    d3 = policy.decide(nav_grid, stuck_state, contact_cell=CellId(5, 5, 0), recent_verified=[CellId(4, 5, 0)], overlay=overlay, supports_rescue=True)
    assert d3.action is RecoveryAction.UNSTUCK_NEARBY
    d4 = policy.decide(nav_grid, stuck_state, contact_cell=CellId(5, 5, 0), recent_verified=[], overlay=overlay, supports_rescue=True)
    assert d4.action is RecoveryAction.BLOCK_AND_REPLAN
    d5 = policy.decide(nav_grid, stuck_state, contact_cell=CellId(5, 5, 0), recent_verified=[], overlay=overlay, supports_rescue=True)
    assert d5.action is RecoveryAction.ABORT
    assert MotionModel.keys_for_world_bearing(45.0, 0.0) == (KeyMask.W | KeyMask.D)


def test_diagonal_requires_both_level_shoulders_even_after_dynamic_closure():
    from maapetit.agent.navigation.v2_contracts import RoutePolicy
    from maapetit.agent.next.l4.nav_planner import TimeCostSearch

    source, dest = CellId(4, 4), CellId(5, 5)
    terrain = _make_sample_grid()
    level = build_nav_grid_from_weighted(terrain, map_id="shore")
    search = TimeCostSearch(MotionProfile())
    overlay = SessionObstacleOverlay(level)
    direct, _ = search.search(level, overlay.snapshot(), RoutePolicy(), source, dest)
    assert len(direct) == 1 and direct[0].kind is SegmentKind.DIAGONAL45
    shoulder = CellId(5, 4)
    to_dest = next(e for e in level.edges_by_src[shoulder] if e.dst == dest)
    overlay.block_step(to_dest)
    detour, _ = search.search(level, overlay.snapshot(), RoutePolicy(), source, dest)
    assert len(detour) == 2 and detour[0].dst == CellId(4, 5)
    assert terrain.terrain is not None
    terrain.terrain.height[4, 5] = 1.2
    cliff = build_nav_grid_from_weighted(terrain, map_id="cliff")
    assert all(e.dst != dest for e in cliff.edges_by_src[source])
    assert all(e.dst != source for e in cliff.edges_by_src[dest])


def test_equal_cost_walk_retains_incoming_direction():
    from maapetit.agent.navigation.v2_contracts import RoutePolicy
    from maapetit.agent.next.l4.nav_planner import TimeCostSearch

    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="open")
    overlay = SessionObstacleOverlay(grid)
    edges, _ = TimeCostSearch(MotionProfile()).search(
        grid, overlay.snapshot(), RoutePolicy(), CellId(2, 3), CellId(12, 7),
    )
    assert len(edges) == 10
    assert sum(a.kind != b.kind for a, b in zip(edges, edges[1:])) == 1
