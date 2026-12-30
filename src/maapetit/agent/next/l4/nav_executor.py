"""L4 Navigation V2 路线执行器、实机协调器与 ``NavigationSession``（双模式 Rehearse / Live）。

严格遵循 ``agent/next/`` 分层约束：
- 仅导入 L4（``nav_planner``）与 L3（``nav_twin``, ``nav_executors``）及公共侧服务，不接触 L1/L2/Runtime；
- 每次执行强制落盘 ``NavEventWriter``（manifest/plan/events.jsonl/summary），并向 ``MinimapStatePublisher``
  同步发布三轨 GPS 状态（计划路径 + 预测轨迹 + 离散观测纠偏 + 动态障碍 + 台阶点）；
- 结束或 ``TaskStopped`` 中止时在 ``finally`` 中强制释放全部键鼠并验证 ``owned_keys == 0``，取消时绝不反向转镜。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import math
from pathlib import Path
from typing import Any

from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.map_nameplate import map_identity
from maapetit.agent.navigation.nav_evidence import map_observations, measure_search
from maapetit.agent.navigation.minimap_bridge import MinimapStatePublisher, read_minimap_nav_target
from maapetit.agent.navigation.nav_events import (
    GpsTrailTracker,
    NavEventWriter,
    NavRunManifest,
    make_run_id,
    save_cache_terrain_preview,
)
from maapetit.agent.navigation.v2_contracts import (
    Arrival,
    CameraReceipt,
    CellId,
    CollisionAssessment,
    FixReason,
    GridPoint,
    KeyMask,
    MotionEvent,
    MotionEventKind,
    MotionPhase,
    NavEdge,
    NavGoal,
    NavGridSnapshot,
    NavPlanError,
    Passage,
    PositionFix,
    RecoveryAction,
    RescueIntent,
    RescueText,
    RoutePlan,
    RouteRequest,
    RouteSegment,
    SegmentKind,
    Suppression,
    TwinFrame,
    TwinState,
    bearing_deg,
    cell_distance,
    wrap_180,
)
from maapetit.agent.next.l3.nav_executors import (
    GroundMotion,
    NavLiveDriver,
    ReversibleCamera,
    StepSequenceExecutor,
)
from maapetit.agent.next.l3.nav_twin import NavigationDigitalTwin
from maapetit.agent.next.l4.island_route import IslandRouteMap, LiveRoute, plan_summary
from maapetit.agent.next.l3.nav_heading import HeadingGuard
from maapetit.agent.next.l4.nav_planner import (
    AnchorPermit,
    AnchorPolicy,
    RecoveryPolicy,
    RoutePreRehearsalPlanner,
    SessionObstacleOverlay,
    dry_approach,
)
from maapetit.agent.next.l4.patrol.route import PatrolRoute, StationJob
from maapetit.agent.task_control import TaskStopped


@dataclass(frozen=True)
class RouteExecutionResult:
    succeeded: bool
    failure_code: str | None
    completed_goals: int
    map_opens: int
    last_fix: PositionFix | None
    arrival_error_cells: float | None
    arrivals: tuple[Arrival, ...]


@dataclass(frozen=True)
class NavV2RunResult:
    succeeded: bool
    mode: str
    island_id: str = ""
    run_id: str = ""
    completed_goals: int = 0
    map_opens: int = 0
    arrival_error_cells: float | None = None
    reason: str = ""
    owned_keys: int = 0
    owned_buttons: int = 0
    in_flight: int = 0


def _suppression_for(kind: SegmentKind, has_active_turn: bool, can_anchor_after: bool) -> Suppression:
    s = Suppression.NONE
    if has_active_turn:
        s |= Suppression.CAMERA_TRANSACTION
    if kind is SegmentKind.SINGLE_STEP:
        s |= Suppression.SINGLE_STEP
    elif kind is SegmentKind.DOUBLE_STEP:
        s |= Suppression.DOUBLE_STEP
    elif kind is SegmentKind.FACE:
        s |= Suppression.BODY_TURN
    elif kind is SegmentKind.TURN:
        s |= Suppression.CAMERA_TRANSACTION
    elif kind is SegmentKind.RESTORE:
        s |= Suppression.RESTORE
    if not can_anchor_after:
        s |= Suppression.NARROW_LANDING
    return s


def _trusted_fix(
    policy: AnchorPolicy, driver: NavLiveDriver, grid: NavGridSnapshot,
    permit: AnchorPermit, predicted: GridPoint | None, writer: NavEventWriter | None = None, cause: str = "",
    *, require_reliable: bool = False,
) -> PositionFix:
    """Retry weak evidence once. A completed search with no fix is terminal."""
    spec = grid.metadata.spec
    for attempt in range(2):
        accepted = False
        try:
            if driver.stopped:
                raise TaskStopped("任务已停止")
            if driver.focus_lost:
                raise NavPlanError("FocusLost")
            if permit.uses_map:
                policy.map_opened(permit)
            began = driver.now_ms()
            fix = None
            try:
                with measure_search() as searches:
                    fix = driver.locate(grid, permit.reason, predicted=predicted if not attempt else None)
            finally:
                if writer and permit.uses_map:
                    writer.write_map_observation(
                        permit.reason.name, driver.now_ms() - began, fix=fix,
                        searches=searches, cause="weak_retry" if attempt else cause,
                    )
            if driver.stopped:
                raise TaskStopped("任务已停止")
            if driver.focus_lost:
                raise NavPlanError("FocusLost")
            if (fix is not None and fix.layer is not None and 0.60 <= fix.score <= 1.0
                    and (not require_reliable or fix.reliable)
                    and began <= fix.captured_ms <= driver.now_ms()
                    and math.isfinite(fix.error_cells) and fix.error_cells >= 0
                    and (fix.body_yaw_deg is None or math.isfinite(fix.body_yaw_deg))
                    and -0.5 <= fix.point.col < spec.width - 0.5 and -0.5 <= fix.point.row < spec.height - 0.5):
                accepted = True
                return fix
        finally:
            policy.complete(permit, accepted=accepted)
        if fix is None and permit.uses_map:
            break
        if attempt == 0:
            retry = policy.evaluate(0.0, safe_stop=True, confirmed_fault=True)
            if retry is None:
                break
            permit = retry
    raise NavPlanError("AnchorUnavailable")


class RouteExecutor:
    """逐段执行 ``RoutePlan``（门控定位 + 光流碰撞自愈 + 可逆镜头栈 + GPS 事件回调）。"""

    def __init__(
        self,
        *,
        grid: NavGridSnapshot,
        planner: RoutePreRehearsalPlanner,
        overlay: SessionObstacleOverlay,
        twin: NavigationDigitalTwin,
        driver: NavLiveDriver,
        ground: GroundMotion,
        camera: ReversibleCamera,
        anchor_policy: AnchorPolicy,
        step_executor: StepSequenceExecutor | None = None,
        recovery_policy: RecoveryPolicy | None = None,
        writer: NavEventWriter | None = None,
        on_progress: Callable[[TwinFrame, RoutePlan | None, PositionFix | None, int, str, int, int, str, GridPoint | None], None] | None = None,
        relock_pitch: Callable[[], bool] | None = None,
    ) -> None:
        self._grid = grid
        self._planner = planner
        self._overlay = overlay
        self._twin = twin
        self._driver = driver
        self._ground = ground
        self._camera = camera
        self._anchor = anchor_policy
        self._step = step_executor
        self._recovery = recovery_policy or RecoveryPolicy()
        self._writer = writer
        self._on_progress = on_progress
        self._relock_pitch = relock_pitch
        self._heading = HeadingGuard(grid, camera, writer)

    def execute(
        self,
        request: RouteRequest,
        *,
        initial_fix: PositionFix | None = None,
        on_arrival: Callable[[Arrival], None] | None = None,
        route_changed: Callable[[], bool] | None = None,
    ) -> RouteExecutionResult:
        arrivals: list[Arrival] = []
        outer_depth = self._camera.pending_depth
        active_turns: dict[int, CameraReceipt] = {}
        last_fix = initial_fix
        measured = initial_fix is not None
        last_err: float | None = None
        goal_idx = 0
        start_rechecked = False
        step_replans = 0
        missed_targets = 0
        landing_layer: int | None = None
        departure: NavEdge | None = None
        clean_walk = False
        retreat: CellId | None = None
        drift_replans: dict[CellId, int] = {}
        replan_limit = 0
        self._recovery.begin_new_leg()

        def fail(code: str) -> RouteExecutionResult:
            if last_fix is not None and goal_idx < len(request.goals):
                target = request.goals[goal_idx].cell
                point = last_fix.point
                remaining_cells = math.hypot(point.col-target.col, point.row-target.row)
                self._driver.log(f"[NavV2] {code}，最后定位 ({point.col:.2f}, {point.row:.2f}) "
                                 f"层 {last_fix.layer}，距目标 {remaining_cells:.2f} 格，目标层 {target.layer}")
            return RouteExecutionResult(
                False, code, goal_idx, self._anchor.map_opens, last_fix, last_err, tuple(arrivals),
            )

        try:
            while goal_idx < len(request.goals):
                if self._driver.stopped:
                    raise TaskStopped("任务已停止")
                if self._driver.focus_lost:
                    return fail("FocusLost")
                if not self._ground.settle():
                    return fail("RouteNotStationary")
                if not active_turns and route_changed is not None and route_changed():
                    return fail("RouteChanged")
                remaining = request.goals[goal_idx:]
                ov_snap = self._overlay.snapshot()
                self._twin.set_overlay_version(ov_snap.version)
                start_frame = self._twin.current
                first_goal = remaining[0]

                if not active_turns and self._within_tolerance(first_goal, start_frame):
                    if first_goal.key_target and (not measured or not last_fix or not last_fix.reliable):
                        last_fix = self._try_anchor(
                            0.0, safe_stop=True, suppressed=Suppression.NONE,
                            key_target=first_goal.cell, leg=goal_idx, seg=-1,
                        )
                        if last_fix is None:
                            return fail("ArrivalUnconfirmed")
                        measured = True
                        continue
                    arr = Arrival(first_goal, start_frame, last_fix, self._goal_error(first_goal, start_frame))
                    last_err = arr.error_cells
                    arrivals.append(arr)
                    if self._writer is not None:
                        self._writer.write_state_change(
                            self._twin.current.seq, self._driver.now_ms(), "Travelling", "AtGoal", f"err_cells={arr.error_cells:.2f}",
                        )
                    if on_arrival is not None:
                        on_arrival(arr)
                    goal_idx += 1
                    self._recovery.begin_new_leg()
                    drift_replans.clear()
                    replan_limit = 0
                    start_rechecked = False
                    step_replans = 0
                    missed_targets = 0
                    continue

                if retreat is not None and not any(
                    e.dst == retreat and e.kind is SegmentKind.AXIS
                    for e in self._grid.edges_by_src.get(self._current_cell(start_frame) or retreat, ())
                ):
                    # A forward heading probe may already have changed cells.
                    retreat = None
                sub_req = replace(
                    request,
                    start=start_frame,
                    goals=remaining,
                    distance_since_fix_m=self._anchor.distance_m,
                    verify_heading=self._heading.needs_check,
                    recovery_exit=retreat,
                    steady_heading=self._anchor.steady_heading and not self._heading.needs_check,
                )
                try:
                    plan = self._planner.rehearse(self._grid, ov_snap, sub_req)
                except NavPlanError as exc:
                    if (
                        exc.code in ("UnsupportedStart", "NoPath", "UnsafeEndpoint", "ArrivalUnconfirmed")
                        and not (exc.code == "NoPath" and measured and self._confirmed_origin(last_fix, start_frame))
                        and not start_rechecked
                        and self._driver.has_localizer
                        and self._camera.pending_depth == outer_depth
                    ):
                        start_rechecked = True
                        fix = self._try_anchor(
                            0.0, safe_stop=True, suppressed=Suppression.NONE, confirmed_fault=True,
                            leg=goal_idx, seg=-1, cause="replan_origin",
                        )
                        if fix is None:
                            return fail(exc.code)
                        last_fix = fix
                        measured = True
                        continue
                    return fail(exc.code)

                if self._heading.needs_reference(start_frame.north_trusted):
                    if not measured or last_fix is None:
                        return fail("HeadingUnconfirmed")
                    self._anchor.reset_motion()
                    last_fix = self._heading.reference(
                        last_fix, self._observe_heading, ov_snap.blocked | request.policy.forbidden,
                    )
                    # Alignment may have changed both the player cell and the
                    # world direction of the movement keys. Compile afresh.
                    continue
                if not replan_limit:
                    # Allow a correction at every 1.8 m checkpoint plus bounded
                    # detours. Replanning must not replenish this leg's allowance.
                    end = plan.goal_end_indices[0] + 1 if plan.goal_end_indices else len(plan.segments)
                    replan_limit = 8 + math.ceil(sum(s.length_m for s in plan.segments[:end]) / 1.8)
                self._write_plan(plan)
                self._emit_progress(self._twin.current, plan, None, f"Planned:{len(plan.segments)}segs", 0, len(plan.segments), "")
                checkpoints = {
                    fix.after_segment: "approach" if fix.step_approach else "precision"
                    for fix in plan.anchors if fix.reason is FixReason.RECOVERY
                }
                next_local_goal = 0
                need_replan = False
                walk_from: int | None = None

                for seg_idx, seg in enumerate(plan.segments):
                    if self._driver.stopped:
                        raise TaskStopped("任务已停止")
                    if self._driver.focus_lost:
                        return fail("FocusLost")
                    if not active_turns and route_changed is not None and route_changed():
                        return fail("RouteChanged")
                    if self._overlay.version != plan.overlay_version:
                        need_replan = True
                        break

                    reached_goal = (
                        remaining[next_local_goal]
                        if (next_local_goal < len(plan.goal_end_indices) and plan.goal_end_indices[next_local_goal] == seg_idx)
                        else None
                    )
                    measured = False
                    overran = False
                    seg_dist_m = seg.length_m
                    suppression = _suppression_for(seg.kind, bool(active_turns), seg.can_anchor_after)

                    if seg.kind.changes_level:
                        if landing_layer is not None or not self._at_approach(seg.entry_edge(), last_fix, departure):
                            return fail("StepUnconfirmed")

                    if seg.kind is SegmentKind.TURN:
                        rec = self._camera.turn(seg.turn_deg)
                        if seg.turn_pair_id is not None:
                            active_turns[seg.turn_pair_id] = rec
                        self._record_turn(rec, "Turn")
                        self._anchor.evaluate(0.0, safe_stop=False, suppressed=Suppression.CAMERA_TRANSACTION)
                    elif seg.kind is SegmentKind.RESTORE:
                        if seg.turn_pair_id is not None and seg.turn_pair_id in active_turns:
                            open_rec = active_turns.pop(seg.turn_pair_id)
                            rec = self._camera.restore(open_rec)
                            self._record_turn(rec, "Restore")
                        else:
                            for rec in self._camera.restore_to_depth(outer_depth):
                                self._record_turn(rec, "Restore")
                            active_turns.clear()
                        self._anchor.evaluate(0.0, safe_stop=False, suppressed=Suppression.RESTORE)
                    elif seg.kind is SegmentKind.FACE:
                        self._ground.execute_segment(seg)
                        self._anchor.evaluate(0.0, safe_stop=False, suppressed=Suppression.BODY_TURN)
                    elif seg.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
                        if self._step is None:
                            return fail("StepExecutorUnavailable")
                        entry_edge = seg.entry_edge()
                        assert entry_edge is not None  # validated by _at_approach
                        clean_walk = False
                        self._anchor.reset_motion()
                        step_res = self._step.execute_segment(seg)
                        step_landing = seg.landing_cell()
                        for trig in step_res.triggers:
                            target_layer = step_landing.layer if step_landing is not None else self._twin.current.state.layer
                            if self._writer is not None:
                                self._writer.write_jump(
                                    seq=self._twin.current.seq,
                                    mono_ms=trig.down_ms,
                                    step_index=trig.step_index,
                                    prompt_score=trig.prompt_score,
                                    down_ms=trig.down_ms,
                                    up_ms=trig.up_ms,
                                    disappeared=trig.disappeared_confirmed,
                                    relit=trig.relit_confirmed,
                                    target_layer=target_layer,
                                    map_opens=self._anchor.map_opens,
                                )
                        self._anchor.queue_layer_change()
                        self._anchor.evaluate(seg_dist_m, safe_stop=False, suppressed=suppression)
                        if not step_res.succeeded:
                            code = step_res.failure_code or "StepUnconfirmed"
                            if code == "PromptNotAppeared" and step_res.executed_steps == 0 and step_replans < 5:
                                if not self._ground.settle():
                                    return fail("RouteNotStationary")
                                # A missing prompt can also mean that the approach
                                # drifted. Do not blame a jump from a different cell.
                                fix = self._try_anchor(
                                    0.0, safe_stop=True, suppressed=Suppression.NONE, confirmed_fault=True,
                                    leg=goal_idx, seg=seg_idx, check_prediction=False, cause="missing_prompt",
                                )
                                if fix is None:
                                    return fail("AnchorUnavailable")
                                if not fix.reliable or fix.layer != entry_edge.src.layer:
                                    return fail("StepUnconfirmed")
                                if self._current_cell(self._twin.current) == entry_edge.src:
                                    self._overlay.block_step(entry_edge)
                                step_replans += 1
                                last_fix = fix
                                measured = True
                                need_replan = True
                                break
                            return fail(code)
                        if not self._ground.settle():
                            return fail("RouteNotStationary")
                        if step_landing is None:
                            return fail("StepUnconfirmed")
                        landing_layer = step_landing.layer
                        seg_dist_m = 0.0
                    else:
                        if departure is None:
                            departure = seg.entry_edge()
                            clean_walk = landing_layer is None
                            walk_from = seg_idx if clean_walk else None
                        move_res = self._ground.execute_segment(seg)
                        overran = move_res.overran
                        if overran:
                            walk_from = None
                        clean_walk = (clean_walk and not overran and not seg.passage.cautious
                                      and not seg.keys.gait_only and seg.kind is not SegmentKind.STAIR)
                        if self._writer is not None:
                            self._writer.write_hold(
                                seg_idx, seg.keys.name or str(seg.keys), move_res.target_ms,
                                move_res.held_ms, move_res.samples, move_res.completed, move_res.released_ms,
                            )
                        if move_res.paused_for_focus:
                            return fail("FocusLost")
                        if not move_res.completed:
                            if self._driver.stopped:
                                raise TaskStopped("任务已停止")
                            last_fix, retreat = self._recover_ground(
                                seg, move_res.assessment, goal_idx, seg_idx, last_fix, request.policy.forbidden,
                            )
                            departure = None
                            measured = True
                            need_replan = True
                            break

                    if need_replan:
                        break

                    if self._writer is not None:
                        st = self._twin.current.state
                        self._writer.write_segment_done(
                            seq=self._twin.current.seq,
                            mono_ms=self._driver.now_ms(),
                            segment_index=seg_idx,
                            kind=seg.kind.value,
                            distance_m=seg.length_m,
                            col=st.col,
                            row=st.row,
                            layer=st.layer,
                            drift_cells=st.estimated_drift_cells,
                            camera_deg=st.camera_yaw_deg,
                            body_deg=st.body_yaw_deg,
                            map_opens=self._anchor.map_opens,
                        )
                    self._emit_progress(
                        self._twin.current, plan, None,
                        f"Seg {seg_idx + 1}/{len(plan.segments)} ({seg.kind.value})",
                        seg_idx + 1, len(plan.segments), seg.kind.value,
                    )

                    # 段边界门控锚点检查
                    can_anchor_here = seg.can_anchor_after and not active_turns and suppression == Suppression.NONE
                    # Consume edits issued during the last movement before confirming
                    # that leg. After arrival its progress cursor is no longer valid.
                    if reached_goal is not None and can_anchor_here and route_changed is not None and route_changed():
                        return fail("RouteChanged")
                    arrival_fix: PositionFix | None = None
                    anchor_changed = False
                    if seg.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
                        landing = seg.landing_cell()
                        can_anchor_here = bool(landing and self._grid.cells[landing].safe_anchor and not active_turns)
                    key_target = reached_goal.cell if (reached_goal is not None and reached_goal.key_target) else None
                    if key_target is not None and not active_turns and self._camera.pending_depth == outer_depth:
                        # A restore or final step suppresses observation during the
                        # segment. Once stationary, require an actual safe landing.
                        can_anchor_here = True
                    if can_anchor_here:
                        before = self._twin.current
                        prev_cell = self._current_cell(before)
                        cause = ("landing" if landing_layer is not None else
                                 "stairs" if seg.kind is SegmentKind.STAIR else
                                 "input_overrun" if overran else
                                 checkpoints[seg_idx] if seg_idx in checkpoints else
                                 "drift" if before.state.estimated_drift_cells > 2.0 else "")
                        fix = self._try_anchor(
                            seg_dist_m, safe_stop=True, suppressed=Suppression.NONE, key_target=key_target,
                            leg=goal_idx, seg=seg_idx, passage=seg.passage,
                            confirmed_fault=bool(cause), cause=cause,
                        )
                        if fix is None and seg.kind is SegmentKind.STAIR:
                            return fail("StepUnconfirmed")
                        if fix is not None:
                            entry, departure = departure, None
                            if (retreat is not None and entry is not None and entry.dst == retreat
                                    and self._current_cell(self._twin.current) == entry.src):
                                # A verified backstep failed at the same cell. Another
                                # facing pulse cannot make this exit traversable.
                                return fail("RecoveryBudgetExhausted")
                            retreat = None
                            self._anchor.reset_motion()
                            prior_fix = last_fix
                            last_fix = arrival_fix = fix
                            measured = True
                            if landing_layer is not None or seg.kind is SegmentKind.STAIR:
                                # A stair may miss its exit and remain at the known entrance.
                                # Only that case can replan a failed edge on the source floor.
                                if (not fix.reliable or (landing_layer is not None and fix.layer != landing_layer)
                                        or math.hypot(fix.point.col - before.state.col, fix.point.row - before.state.row) > 1.5):
                                    return fail("StepUnconfirmed")
                            elif fix.layer != before.state.layer:
                                return fail("StepUnconfirmed")
                            elif not fix.reliable:
                                return fail("StepUnconfirmed" if cause == "approach" else "AnchorUnavailable")
                            landing_layer = None
                            missed = reached_goal is not None and not self._within_tolerance(reached_goal, self._twin.current)
                            anchor_changed = self._current_cell(self._twin.current) != prev_cell
                            landed = seg.landing_cell()
                            stair_miss = seg.kind is SegmentKind.STAIR and landed is not None and fix.layer != landed.layer
                            partial = False
                            if prior_fix is not None and (reached_goal is None or missed) and not stair_miss:
                                if (seg.kind in (SegmentKind.AXIS, SegmentKind.DIAGONAL45)
                                        and walk_from is not None and entry is not None
                                        and self._short_progress(prior_fix, fix, before)):
                                    contact = self._partial_contact(prior_fix, fix, plan, walk_from, seg_idx)
                                    if contact is not None:
                                        entry = contact
                                        partial = True
                            if stair_miss or partial or ((reached_goal is None or missed) and self._stalled(prior_fix, fix, before, entry)):
                                # A wall slide cannot be used to calibrate camera yaw.
                                if entry is None or entry.src != self._current_cell(self._twin.current) or fix.score < .7:
                                    return fail("StepUnconfirmed" if stair_miss else "HeadingMismatch")
                                if step_replans >= 3:
                                    return fail("RecoveryBudgetExhausted")
                                step_replans += 1
                                self._heading.invalidate()
                                prior = (self._grid.metadata.spec.clamp_cell(prior_fix.point.col, prior_fix.point.row, entry.src.layer)
                                         if partial and prior_fix else None)
                                view = self._overlay.block_step(entry)
                                exits = self._recovery.retreat_options(
                                    self._grid, entry.src, entry.dst, prior, view, request.policy.forbidden,
                                )
                                retreat = exits[-1] if exits else None
                                if self._writer:
                                    self._writer.write_recovery(
                                        seq=self._twin.current.seq, mono_ms=self._driver.now_ms(),
                                        flow_state="StairMiss" if stair_miss else "NoProgress",
                                        action="RetreatAndReplan" if retreat else "BlockAndReplan",
                                        reason="PartialProgress" if partial else "DirectedEdge", overlay_version=view.version,
                                        retreat_cell=(retreat.col, retreat.row, retreat.layer) if retreat else None,
                                    )
                                need_replan = True
                                break
                            if prior_fix is not None and (reached_goal is None or missed) and seg.kind in (
                                SegmentKind.AXIS, SegmentKind.DIAGONAL45,
                            ):
                                # A stopped or sliding avatar has no reliable
                                # displacement bearing. Never trim from noise.
                                if self._short_progress(prior_fix, fix, before):
                                    return fail("AnchorUnavailable")
                                trimmed = self._heading.check(
                                    prior_fix, GridPoint(before.state.col, before.state.row),
                                    fix, before.state.camera_yaw_deg,
                                    blocked=ov_snap.blocked | request.policy.forbidden,
                                )
                                if not trimmed and clean_walk and not self._heading.needs_check:
                                    self._anchor.observe_walk(prior_fix, fix, before.state)
                                    self._twin.observe_stride(prior_fix, fix, before)
                                anchor_changed = anchor_changed or trimmed
                            if self._confirmed_origin(fix, self._twin.current):
                                # A completed key release is not evidence that we crossed a risk cell.
                                observed = self._current_cell(self._twin.current)
                                if observed is not None:
                                    self._overlay.crossed((observed,))
                            if missed:
                                missed_targets += 1
                                if missed_targets > 3:
                                    return fail("ArrivalUnconfirmed")
                                need_replan = True
                                break
                    elif seg.kind in (SegmentKind.AXIS, SegmentKind.DIAGONAL45, SegmentKind.STAIR):
                        self._anchor.evaluate(seg_dist_m, safe_stop=False, suppressed=suppression, passage=seg.passage)

                    while next_local_goal < len(plan.goal_end_indices) and plan.goal_end_indices[next_local_goal] == seg_idx:
                        g = remaining[next_local_goal]
                        if g.key_target and (arrival_fix is None or not self._within_tolerance(g, self._twin.current)):
                            return fail("ArrivalUnconfirmed")
                        next_local_goal += 1
                        err = self._goal_error(g, self._twin.current)
                        last_err = err
                        arr = Arrival(g, self._twin.current, arrival_fix, err)
                        arrivals.append(arr)
                        if self._writer is not None:
                            self._writer.write_state_change(
                                self._twin.current.seq, self._driver.now_ms(), "Travelling", "AtGoal", f"err_cells={arr.error_cells:.2f}",
                            )
                        if on_arrival is not None:
                            on_arrival(arr)
                        goal_idx += 1
                        self._recovery.begin_new_leg()
                        drift_replans.clear()
                        replan_limit = 0
                        start_rechecked = False
                        step_replans = 0
                        missed_targets = 0
                    if anchor_changed and seg_idx + 1 < len(plan.segments):
                        # A repeated fix at the same cell may indicate no progress
                        # even if the optical flow appeared normal on every hold.
                        corrected = self._current_cell(self._twin.current)
                        if corrected is not None:
                            drift_replans[corrected] = drift_replans.get(corrected, 0) + 1
                            # Bound oscillation across distinct cells as well as at one cell.
                            if drift_replans[corrected] > 3 or (replan_limit and sum(drift_replans.values()) > replan_limit):
                                return fail("ArrivalUnconfirmed")
                        need_replan = True
                        break

                if not need_replan and next_local_goal == len(remaining):
                    break
        finally:
            # 失焦或取消时只释放已有输入，不能发送镜头反向回转。
            if not self._driver.stopped and not self._driver.focus_lost and (
                active_turns or self._camera.pending_depth > outer_depth
            ):
                for rec in self._camera.restore_to_depth(outer_depth):
                    self._record_turn(rec, "Restore")
                active_turns.clear()

        return RouteExecutionResult(
            succeeded=(goal_idx >= len(request.goals)),
            failure_code=None if goal_idx >= len(request.goals) else "IncompleteRoute",
            completed_goals=goal_idx,
            map_opens=self._anchor.map_opens,
            last_fix=last_fix,
            arrival_error_cells=last_err,
            arrivals=tuple(arrivals),
        )

    def _observe_heading(self, *, require_reliable: bool = True) -> PositionFix:
        fix = self._try_anchor(
            0.0, safe_stop=True, suppressed=Suppression.NONE, confirmed_fault=True,
            seg=-1, check_prediction=False, cause="heading", require_reliable=require_reliable,
        )
        if fix is None:
            raise NavPlanError("HeadingUnconfirmed")
        return fix

    def _try_anchor(
        self,
        traveled_m: float,
        *,
        safe_stop: bool,
        suppressed: Suppression,
        key_target: CellId | None = None,
        confirmed_fault: bool = False,
        leg: int = 0,
        seg: int = 0,
        passage: Passage = Passage.ROAD,
        check_prediction: bool = True,
        require_reliable: bool = False,
        cause: str = "",
    ) -> PositionFix | None:
        if not self._driver.has_localizer:
            self._anchor.evaluate(traveled_m, safe_stop=False, suppressed=suppressed)
            return None
        current = self._current_cell(self._twin.current)
        actual = self._grid.get(current) if current is not None else None
        if check_prediction and actual is not None and not actual.safe_anchor:
            if confirmed_fault:
                raise NavPlanError("UnsafeEndpoint")
            safe_stop = False
        if safe_stop and not self._ground.settle():
            raise NavPlanError("RouteNotStationary")
        permit = self._anchor.evaluate(
            traveled_m,
            safe_stop=safe_stop,
            suppressed=suppressed,
            key_target=key_target,
            confirmed_fault=confirmed_fault,
            passage=passage,
            north_and_pitch_ready=self._twin.current.pitch_locked and (
                self._twin.current.north_trusted or (seg == -1 and not self._camera.pending_depth)
            ),
        )
        if permit is None:
            return None
        pred_before = self._twin.current
        pred_pt = GridPoint(pred_before.state.col, pred_before.state.row) if pred_before.position_valid else None
        fix = _trusted_fix(
            self._anchor, self._driver, self._grid, permit, pred_pt, self._writer, cause,
            require_reliable=require_reliable or key_target is not None,
        )
        self._twin.apply(MotionEvent(pred_before.seq + 1, fix.captured_ms, MotionEventKind.FIX, fix=fix))
        if self._writer is not None:
            self._writer.write_fix_applied(
                seq=self._twin.current.seq,
                mono_ms=fix.captured_ms,
                map_id=self._grid.metadata.map_id,
                reason=fix.reason.name,
                pred_cell=(pred_before.state.col, pred_before.state.row, pred_before.state.layer) if pred_before.position_valid else None,
                obs_cell=(fix.point.col, fix.point.row, fix.layer if fix.layer is not None else pred_before.state.layer),
                meters_per_cell=self._grid.metadata.spec.meters_per_cell,
                map_opens=self._anchor.map_opens,
                score=fix.score,
                leg=leg,
                segment=seg,
            )
        self._emit_progress(self._twin.current, None, fix, f"MapFix:{fix.reason.name}", seg, 0, "Fix", pred_pt)
        return fix

    def relocalize_after_work(self) -> PositionFix:
        if self._driver.stopped:
            raise TaskStopped("任务已停止")
        if self._driver.focus_lost:
            raise NavPlanError("FocusLost")
        if not self._ground.settle():
            raise NavPlanError("RouteNotStationary")
        if self._relock_pitch is not None and not self._relock_pitch():
            raise NavPlanError("PitchUnverified")
        self._heading.invalidate()
        fix = self._try_anchor(0.0, safe_stop=True, suppressed=Suppression.NONE, confirmed_fault=True, cause="rescue")
        if fix is None:
            raise NavPlanError("AnchorUnavailable")
        return fix

    def _record_turn(self, receipt: CameraReceipt, scope: str) -> None:
        if self._writer is not None:
            self._writer.write_turn(
                seq=self._twin.current.seq,
                mono_ms=self._driver.now_ms(),
                receipt_id=receipt.receipt_id,
                requested_deg=receipt.requested_deg,
                before_deg=receipt.before_deg,
                sent_dx=receipt.sent_dx,
                net_dx=receipt.net_dx,
                scope=scope,
                completed=receipt.completed,
            )

    def _write_plan(self, plan: RoutePlan) -> None:
        if self._writer is None:
            return
        view = self._overlay.snapshot()
        def xyz(c: CellId) -> tuple[int, int, int]:
            return c.col, c.row, c.layer
        self._writer.write_plan({
            **plan_summary(plan), "monoMs": self._driver.now_ms(),
            "blocked": sorted(xyz(c) for c in view.blocked),
            "blockedSteps": sorted((xyz(a), xyz(b)) for a, b in view.blocked_steps),
            "riskSeconds": sorted((xyz(c), seconds) for c, seconds in view.risk_seconds.items()),
        })

    def _emit_progress(
        self, frame: TwinFrame, plan: RoutePlan | None, fix: PositionFix | None,
        status: str, seg_idx: int, seg_total: int, seg_kind: str,
        pred_before: GridPoint | None = None,
    ) -> None:
        if self._on_progress is not None:
            self._on_progress(frame, plan, fix, self._anchor.map_opens, status, seg_idx, seg_total, seg_kind, pred_before)

    def _at_approach(self, edge: NavEdge | None, fix: PositionFix | None, departure: NavEdge | None) -> bool:
        """Use a measured entrance, or the adjacent dry approach for a non-stopping seam."""
        if edge is None or self._current_cell(self._twin.current) != edge.src:
            return False
        if not self._driver.has_localizer:
            return True
        if fix is None or not fix.reliable or fix.layer != edge.src.layer:
            return False
        cell = self._grid.metadata.spec.clamp_cell(fix.point.col, fix.point.row, edge.src.layer)
        if cell == edge.src:
            return True
        return bool(not self._grid.cells[edge.src].safe_anchor and departure
                    and departure.src == cell and departure.dst == edge.src
                    and dry_approach(self._grid, departure))

    def _confirmed_origin(self, fix: PositionFix | None, frame: TwinFrame) -> bool:
        cell = self._current_cell(frame)
        return bool(fix and cell and fix.layer == cell.layer and self._grid.has_walkable(cell)
                    and fix.score >= .8 and max(abs(fix.point.col-cell.col), abs(fix.point.row-cell.row))
                    + fix.error_cells < .5)

    def _partial_contact(
        self, start: PositionFix, fix: PositionFix, plan: RoutePlan, first: int, last: int,
    ) -> NavEdge | None:
        """A short, aligned displacement identifies a possible exit, never a permanent wall."""
        current = self._current_cell(self._twin.current)
        if (current is None or start.layer != current.layer or fix.layer != current.layer
                or min(start.score, fix.score) < .8 or max(start.error_cells, fix.error_cells) > .35
                or fix.captured_ms <= start.captured_ms or fix.body_yaw_deg is None
                or not self._grid.cells.get(current) or not self._grid.cells[current].safe_anchor):
            return None
        origin = self._grid.metadata.spec.clamp_cell(start.point.col, start.point.row, current.layer)
        contact = plan.exit_after_progress(first, last, origin, current)
        if contact is None:
            return None
        dx, dy = fix.point.col - start.point.col, fix.point.row - start.point.row
        heading = bearing_deg(current.col, current.row, contact.dst.col, contact.dst.row)
        delta = wrap_180(bearing_deg(0., 0., dx, dy) - heading)
        if (math.hypot(dx, dy) <= start.error_cells + fix.error_cells or abs(delta) > 18.
                or abs(wrap_180(fix.body_yaw_deg-heading)) > 20.):
            return None
        return contact

    @staticmethod
    def _short_progress(start: PositionFix, fix: PositionFix, predicted: TwinFrame) -> bool:
        expected = math.hypot(predicted.state.col - start.point.col, predicted.state.row - start.point.row)
        actual = math.hypot(fix.point.col - start.point.col, fix.point.row - start.point.row)
        return start.layer == fix.layer and expected >= 2 and actual < .45 * expected

    def _stalled(
        self, start: PositionFix | None, fix: PositionFix, predicted: TwinFrame, edge: NavEdge | None,
    ) -> bool:
        if start is None or edge is None or start.layer is None or start.layer != fix.layer or min(start.score, fix.score) < .70:
            return False
        expected = math.hypot(predicted.state.col - start.point.col, predicted.state.row - start.point.row)
        actual = math.hypot(fix.point.col - start.point.col, fix.point.row - start.point.row)
        return (expected >= .85 and actual < .32
                and edge.src == self._grid.metadata.spec.clamp_cell(start.point.col, start.point.row, start.layer)
                and ((expected < 2 and min(start.score, fix.score) >= .8 and max(start.error_cells, fix.error_cells) <= .5)
                     or self._grid.cells[edge.src].passage.cautious or self._grid.cells[edge.dst].passage.cautious
                     or sum(e.kind is SegmentKind.AXIS for e in self._grid.edges_by_src[edge.src]) < 4))

    def _recover_ground(
        self, segment: RouteSegment, assessment: CollisionAssessment, leg: int, index: int,
        previous: PositionFix | None, forbidden: frozenset[CellId],
    ) -> tuple[PositionFix, CellId | None]:
        """Stop first. Never learn a collision or backtrack from a dead-reckoned cell."""
        if self._camera.pending_depth:
            raise NavPlanError("CameraNotSettled")
        try:
            fix = self._try_anchor(
                0.0, safe_stop=True, suppressed=Suppression.NONE, confirmed_fault=True, leg=leg, seg=index,
                check_prediction=False, cause="contact",
            )
            if fix is None or fix.score < .62 or fix.error_cells > .65:
                raise NavPlanError("AnchorUnavailable")
            uncertain = fix.score < .7
            first = self._current_cell(self._twin.current)
            if first is None or not (origin := self._grid.get(first)) or not origin.safe_anchor:
                raise NavPlanError("UnsafeEndpoint")
            if uncertain:
                # Reuse the mandatory post-contact facing check. In a weak
                # fix the short pulse may verify a pointer, never start a walk.
                if (not previous or previous.layer != fix.layer
                        or segment.kind not in (SegmentKind.AXIS, SegmentKind.DIAGONAL45)):
                    raise NavPlanError("AnchorUnavailable")
                self._anchor.reset_motion()
                fix = self._heading.reference(
                    fix, lambda: self._observe_heading(require_reliable=False),
                    self._overlay.snapshot().blocked | forbidden, verify_contact=True,
                )
            current = self._current_cell(self._twin.current)
            node = self._grid.get(current) if current is not None else None
            if current is None or node is None or not node.safe_anchor:
                raise NavPlanError("UnsafeEndpoint")
        except NavPlanError as exc:
            if self._writer:
                self._writer.write_recovery(
                    seq=self._twin.current.seq, mono_ms=self._driver.now_ms(), flow_state=assessment.state.value,
                    action="Stop", reason=exc.code, overlay_version=self._overlay.version,
                )
            raise

        # An off-route fix cannot establish which planned edge was obstructed.
        # Give the planner the actual starting cell, including for a safe detour.
        contact = next((edge.dst for edge in segment.edges if edge.src == current), None)
        prior = (self._grid.metadata.spec.clamp_cell(previous.point.col, previous.point.row, previous.layer)
                 if previous is not None and previous.layer is not None and previous.score >= .7 else None)
        direction = contact
        if uncertain and (direction is None or first != current):
            # A fractional correction may cross a raster boundary. Use the
            # attempted bearing for a temporary detour only.
            contact = direction = None
            edge = segment.entry_edge()
            if edge and edge.src.layer == current.layer:
                direction = CellId(current.col + edge.dst.col - edge.src.col,
                                   current.row + edge.dst.row - edge.src.row, current.layer)
        options = self._recovery.retreat_options(
            self._grid, current, direction, prior, self._overlay.snapshot(), forbidden,
        ) if direction is not None else []
        if uncertain and not any(self._recovery.is_safe_dry_standing_cell(self._grid, c) for c in options):
            if self._writer:
                self._writer.write_recovery(
                    seq=self._twin.current.seq, mono_ms=self._driver.now_ms(), flow_state=assessment.state.value,
                    action="Stop", reason="NoVerifiedExit", overlay_version=self._overlay.version,
                )
            raise NavPlanError("AnchorUnavailable")
        decision = self._recovery.decide(
            self._grid, assessment, contact_cell=contact,
            recent_verified=options, overlay=self._overlay, supports_rescue=False,
            detour_only=direction if uncertain else None, evidence_id=f"{fix.evidence_id}:{fix.captured_ms}",
        )
        if self._writer:
            hit, back = decision.contact_cell, decision.retreat_cell
            self._writer.write_recovery(
                seq=self._twin.current.seq, mono_ms=self._driver.now_ms(), flow_state=assessment.state.value,
                action=decision.action.value, reason=decision.reason,
                contact_cell=(hit.col, hit.row, hit.layer) if hit else None,
                retreat_cell=(back.col, back.row, back.layer) if back else None,
                overlay_version=decision.overlay_version,
            )
        if decision.action is RecoveryAction.ABORT:
            raise NavPlanError("RecoveryBudgetExhausted")
        if not uncertain:
            self._heading.invalidate()
        return fix, decision.retreat_cell

    def _current_cell(self, frame: TwinFrame) -> CellId | None:
        if not frame.position_valid:
            return None
        return self._grid.metadata.spec.clamp_cell(frame.state.col, frame.state.row, frame.state.layer)

    @staticmethod
    def _goal_error(goal: NavGoal, frame: TwinFrame) -> float:
        return cell_distance(frame.state.col - goal.cell.col, frame.state.row - goal.cell.row)

    def _within_tolerance(self, goal: NavGoal, frame: TwinFrame) -> bool:
        return frame.position_valid and goal.contains(frame.state)


def _plan_to_waypoints_px(plan: RoutePlan | None, grid: NavGridSnapshot) -> list[dict[str, Any]]:
    if plan is None or not plan.trajectory:
        return []
    spec = grid.metadata.spec
    jump_ends = {
        (round(s.expected_end.col), round(s.expected_end.row))
        for s in plan.segments
        if s.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP)
    }
    out: list[dict[str, Any]] = []
    for tp in plan.trajectory:
        px, py = spec.cell_to_px(tp.pose.col, tp.pose.row)
        is_jump = (round(tp.pose.col), round(tp.pose.row)) in jump_ends
        out.append({"x": px, "y": py, "jump": is_jump})
    return out


def _plan_step_cells_px(plan: RoutePlan | None, grid: NavGridSnapshot) -> list[tuple[float, float, int]]:
    if plan is None:
        return []
    spec = grid.metadata.spec
    pts: list[tuple[float, float, int]] = []
    for seg in plan.segments:
        if seg.kind not in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
            continue
        for cell in seg.traversed_cells():
            px, py = spec.cell_to_px(cell.col, cell.row)
            pts.append((px, py, cell.layer))
    return pts


def _overlay_obstacles_px(overlay: SessionObstacleOverlay, grid: NavGridSnapshot) -> tuple[list[tuple[float, float, int]], list[tuple[float, float, int, float]]]:
    snap = overlay.snapshot()
    spec = grid.metadata.spec
    hard = [(*spec.cell_to_px(c.col, c.row), c.layer) for c in snap.blocked]
    soft = [(*spec.cell_to_px(c.col, c.row), c.layer, r) for c, r in snap.risk_seconds.items()]
    return (hard, soft)


def _bind_locator(
    driver: NavLiveDriver, island: IslandRouteMap, store: IslandCacheStore, pano: Frame,
    owner: tuple[str, str], route: LiveRoute | PatrolRoute | None = None,
) -> None:
    identity, terrain = island.grid.metadata, island.terrain
    name, exclude_planet = owner

    def verify() -> None:
        island.ensure_current(store)
        if map_identity(store.root, island.calibration, identity.planet_name) != owner:
            raise NavPlanError("MapChanged")
        if isinstance(route, LiveRoute):
            route.ensure_owner(island)

    driver.bind_map_context(NavLiveDriver.make_map_context(
        pano_bgr=pano, meta=island.metadata, tmp_dir=store.root / "_tmp_nav_v2",
        island_id=identity.map_id, planet_name=exclude_planet, self_name=name,
        terrain_height=terrain.terrain.height if terrain.terrain is not None else None,
        terrain_code=terrain.terrain_code, resolution_px=identity.spec.resolution_px,
        world_grid=WorldGrid.from_meta(island.metadata.get("world_grid")),
        search_hint=route.search_hint(island) if isinstance(route, LiveRoute) else None,
    ), verify=verify)


def run_nav_v2_goto(
    driver: NavLiveDriver,
    *,
    mode: str = "live",
    island_id: str = "",
    target_x: float | None = None,
    target_y: float | None = None,
    start_x: float | None = None,
    start_y: float | None = None,
    north_reset: bool = False,
    anchor_meters: float = 6.0,
    travel_mode: str = "walk",
    cache_root: Path | str | None = None,
    route: LiveRoute | PatrolRoute | None = None,
) -> NavV2RunResult:
    """Navigation V2 独立入口协调器（支持 ``rehearse`` 离线预演与 ``live`` 实机执行）。"""
    eff_mode = "rehearse" if str(mode).strip().lower() == "rehearse" else "live"
    store = IslandCacheStore(cache_root)
    runtime_base = store.root.parent if store.root.name == "islands" else store.root
    nav_cmd = None if route else read_minimap_nav_target(runtime_base)
    from_target_file = nav_cmd is not None and (target_x is None or target_y is None)
    target_options = nav_cmd if from_target_file else None

    if route is not None:
        cid = route.island_id
        tx = ty = 0.0  # Session goals are resolved as a group after loading this map.
    elif target_x is not None and target_y is not None:
        tx, ty = float(target_x), float(target_y)
        cid = str(island_id or (nav_cmd["island_id"] if nav_cmd else "") or "").strip()
    elif nav_cmd is not None:
        if island_id and island_id != nav_cmd["island_id"]:
            return NavV2RunResult(False, eff_mode, island_id=island_id, reason="MapChanged")
        tx, ty = float(nav_cmd["x"]), float(nav_cmd["y"])
        cid = str(island_id or nav_cmd["island_id"] or "").strip()
    else:
        driver.log("[NavV2] 中止：尚未在小地图点选目标（或通过参数传入 target_x / target_y）。")
        return NavV2RunResult(False, eff_mode, reason="no_target")

    if not (math.isfinite(tx) and math.isfinite(ty)):
        driver.log("[NavV2] 中止：目标坐标包含非法 NaN/Inf。")
        return NavV2RunResult(False, eff_mode, island_id=cid, reason="invalid_target")

    if not cid:
        cached_ids = store.list_island_ids()
        if not cached_ids:
            driver.log("[NavV2] 中止：未找到岛屿缓存，请先执行岛屿地图初始化。")
            return NavV2RunResult(False, eff_mode, reason="no_island_cache")
        if len(cached_ids) > 1:
            driver.log("[NavV2] 中止：存在多个岛屿缓存，请显式指定 island_id。")
            return NavV2RunResult(False, eff_mode, reason="ambiguous_island_cache")
        cid = cached_ids[0]

    try:
        island = IslandRouteMap.load(store, cid, anchor_meters=anchor_meters, travel_mode=travel_mode)
    except NavPlanError as exc:
        driver.log(f"[NavV2] 无法载入地图：{exc.code}")
        return NavV2RunResult(False, eff_mode, island_id=cid, reason=exc.code)
    meta, wgrid, nav_grid = island.metadata, island.terrain, island.grid
    profile = island.profile
    spec = nav_grid.metadata.spec
    planet_name = nav_grid.metadata.planet_name
    owner = map_identity(store.root, island.calibration, planet_name) if eff_mode == "live" else ("", "")
    pano = store.load_pano(cid) if eff_mode == "live" and nav_grid.metadata.supports_map_ui else None
    if eff_mode == "live" and (pano is None or not nav_grid.metadata.supports_map_ui):
        return NavV2RunResult(False, eff_mode, island_id=cid, reason="ScanRequired")
    obj = store.load_objects(cid)
    active_trees = [t for t in (obj.trees if obj is not None else ()) if not t.removed]
    pw = int(wgrid.pano_w or spec.width * spec.resolution_px)
    ph = int(wgrid.pano_h or spec.height * spec.resolution_px)
    island_dir = store.island_dir(cid)
    has_cache_img = (island_dir / "cache_terrain.png").is_file() or (save_cache_terrain_preview(island_dir, wgrid) is not None)
    base_avail = (["scan"] if nav_grid.metadata.supports_map_ui else []) + (["cache"] if has_cache_img else [])
    driver.set_calibration(profile.deg_per_mouse_px)
    planner = RoutePreRehearsalPlanner(profile)
    persist_path = runtime_base / "navigation" / "learned_obstacles.json"
    overlay = SessionObstacleOverlay(nav_grid, persistence_path=persist_path if eff_mode == "live" else None)

    run_id = make_run_id(f"v2_{eff_mode}")
    tracker = GpsTrailTracker(run_id=run_id, mode=eff_mode, tile_px=spec.resolution_px)
    tracker.set_available_layers(nav_grid.layers)
    pub = MinimapStatePublisher(cache_root=runtime_base)
    writer = NavEventWriter(run_id, cache_root=runtime_base, clock_ms=driver.now_ms)
    writer.write_manifest(NavRunManifest(
        run_id=run_id,
        case="IslandPatrol" if isinstance(route, PatrolRoute) else "NavV2Goto",
        mode=eff_mode,
        map_id=cid,
        map_revision=nav_grid.metadata.map_revision,
        profile_id=profile.profile_id,
    ))

    try:
        if route is not None:
            goals = route.bind(island, overlay)
        else:
            reviewed = from_target_file and nav_cmd is not None and "map_revision" in nav_cmd
            if reviewed and nav_cmd is not None:
                island.check(nav_cmd)
            elif from_target_file and meta.get("map_revision"):
                raise NavPlanError("MapChanged")
            goal_cell = island.resolve({"x": tx, "y": ty}, overlay.snapshot().blocked, exact=reviewed)
            goals = (NavGoal(cell=goal_cell, tolerance_cells=0.85, key_target=True),)
    except (NavPlanError, OSError) as exc:
        reason = exc.code if isinstance(exc, NavPlanError) else "RouteStatusUnavailable"
        writer.write_summary(outcome="Failed", failure_code=reason)
        writer.close()
        return NavV2RunResult(False, eff_mode, island_id=cid, run_id=run_id, reason=reason)
    goal = goals[-1]

    outcome = "Failed"
    failure_code: str | None = None
    map_opens = 0
    completed_goals = 0
    arrival_err: float | None = None
    active_plan: RoutePlan | None = None
    last_score = 0.0
    anchor_policy = AnchorPolicy(uses_map=nav_grid.metadata.supports_map_ui, threshold_meters=profile.anchor_meters)

    def _target() -> tuple[int, int]:
        target = route.target() if route else goal
        return target.cell.col, target.cell.row

    def _publish_state(
        frame: TwinFrame,
        plan: RoutePlan | None,
        fix: PositionFix | None,
        opens: int,
        status: str,
        seg_idx: int,
        seg_total: int,
        seg_kind: str,
        *,
        pred_before: GridPoint | None = None,
        coord_state: str = "Travelling",
        force: bool = False,
    ) -> None:
        nonlocal active_plan, last_score
        if fix is not None:
            last_score = fix.score
        if plan is not None:
            active_plan = plan
            tracker.set_step_cells(_plan_step_cells_px(plan, nav_grid))
        hard_px, soft_px = _overlay_obstacles_px(overlay, nav_grid)
        tracker.set_obstacles(hard=hard_px, soft=soft_px)

        px, py = spec.cell_to_px(frame.state.col, frame.state.row) if frame.position_valid else (0.0, 0.0)
        if frame.position_valid:
            tracker.record_predicted(px, py, layer=frame.state.layer, force=(fix is not None))
            writer.record_prediction(frame.state.col, frame.state.row)
        if fix is not None:
            obs_px = spec.cell_to_px(fix.point.col, fix.point.row)
            pred_px = spec.cell_to_px(pred_before.col, pred_before.row) if pred_before is not None else None
            tracker.record_fix(
                obs_xy=obs_px,
                pred_xy=pred_px,
                layer=fix.layer if fix.layer is not None else frame.state.layer,
                error_cells=None,
                reason=fix.reason.name,
                seq=frame.seq,
            )

        pose_dict = {
            "x": px,
            "y": py,
            "yaw_deg": frame.state.body_yaw_deg,
            "yaw_known": frame.body_known,
            "sigma_xy": frame.state.estimated_drift_cells * spec.resolution_px,
            "sigma_yaw": 5.0,
            "confidence": last_score / (1.0 + frame.state.estimated_drift_cells * 0.25) if eff_mode == "live" else 0.0,
            "source": (
                "nav_v2_estimate" if eff_mode == "live" and not tracker.at_last_fix(px, py, frame.state.layer)
                else f"nav_v2_{eff_mode}"
            ),
            "z": frame.state.elevation_m,
            "z_source": "navmesh",
            "grid_cell": [int(round(frame.state.col)), int(round(frame.state.row))],
            "elevation_tier": frame.state.layer,
        } if frame.position_valid else None

        pub.publish(
            active=True,
            task_name="nav_v2_goto",
            phase="rehearse" if eff_mode == "rehearse" else "navigating",
            status_text=status,
            island_id=cid,
            planet_name=planet_name,
            pano_w=pw,
            pano_h=ph,
            tile_px=spec.resolution_px,
            pose=pose_dict,
            current_path=_plan_to_waypoints_px(active_plan, nav_grid),
            target_xy=spec.cell_to_px(*_target()),
            trees=active_trees,
            overrides_revision=island.edits, map_revision=nav_grid.metadata.map_revision,
            gps=tracker.to_gps_payload(
                coordinator_state=coord_state,
                motion_phase=frame.phase.value,
                display_layer=frame.state.layer,
                camera_yaw_deg=frame.state.camera_yaw_deg,
                body_yaw_deg=frame.state.body_yaw_deg,
                drift_cells=frame.state.estimated_drift_cells,
                map_opens=opens,
                next_anchor_reason="Rehearse" if eff_mode == "rehearse" else "Policy",
                segment_index=seg_idx,
                segment_total=seg_total,
                segment_kind=seg_kind,
                base_layer_available=base_avail,
            ),
            force=force,
        )

    try:
        if eff_mode == "rehearse":
            # 离线预演：零键鼠操作，直接计算完整分段与预测 GPS 轨迹并发布至悬浮小地图
            if start_x is not None and start_y is not None:
                s_cell = nav_grid.nearest_walkable(spec.px_to_cell(start_x, start_y), max_radius=8)
            else:
                s_cell = nav_grid.nearest_walkable(GridPoint(spec.width * 0.5, spec.height * 0.5), max_radius=24)
            if s_cell is None:
                failure_code = "UnsupportedStart"
                return NavV2RunResult(False, eff_mode, island_id=cid, run_id=run_id, reason=failure_code)
            init_frame = island.frame(s_cell, driver.now_ms())
            try:
                plan = planner.rehearse(nav_grid, overlay.snapshot(), island.request(init_frame, goals, target_options))
                writer.write_plan(plan_summary(plan))
            except NavPlanError as exc:
                failure_code = exc.code
                driver.log(f"[NavV2 预演] 规划失败: {exc.code}")
                return NavV2RunResult(False, eff_mode, island_id=cid, run_id=run_id, reason=exc.code)

            for tp in plan.trajectory:
                tpx, tpy = spec.cell_to_px(tp.pose.col, tp.pose.row)
                tracker.record_predicted(tpx, tpy, layer=tp.pose.layer, force=True)
            end_state = plan.segments[-1].expected_end if plan.segments else init_frame.state
            end_frame = replace(init_frame, seq=len(plan.segments), state=end_state)
            for idx, seg in enumerate(plan.segments):
                writer.write_segment_done(
                    seq=idx + 1, mono_ms=driver.now_ms(), segment_index=idx, kind=seg.kind.value,
                    distance_m=seg.length_m, col=seg.expected_end.col, row=seg.expected_end.row,
                    layer=seg.expected_end.layer, drift_cells=seg.drift_after_cells,
                    camera_deg=seg.expected_end.camera_yaw_deg, body_deg=seg.expected_end.body_yaw_deg, map_opens=0,
                )
            arrival_err = cell_distance(end_state.col - goal.cell.col, end_state.row - goal.cell.row)
            completed_goals = 1
            outcome = "Completed"
            _publish_state(
                end_frame, plan, None, 0,
                f"[预演完成] {len(plan.segments)} 段 · 预计 {plan.total_seconds:.1f}s",
                len(plan.segments), len(plan.segments), "Rehearse",
                coord_state="AtGoal", force=True,
            )
            driver.log(f"[NavV2 预演] 成功：{len(plan.segments)} 段，预计 {plan.total_seconds:.1f}s，终点格 ({goal.cell.col},{goal.cell.row},L{goal.cell.layer})。")
            return NavV2RunResult(True, eff_mode, island_id=cid, run_id=run_id, completed_goals=1, map_opens=0, arrival_error_cells=arrival_err, reason="rehearse_ok")

        # ── Live 实机执行 ─────────────────────────────────────────────
        if pano is None:
            raise NavPlanError("ScanRequired")
        _bind_locator(driver, island, store, pano, owner, route)
        driver.record_frames(writer.evidence_dir)

        unanchored = TwinFrame(
            seq=0,
            mono_ms=driver.now_ms(),
            state=TwinState(float("nan"), float("nan"), 0, 0.0, 0.0, 0.0, 0.0, KeyMask.NONE, 0.0, 0.0),
            phase=MotionPhase.IDLE,
            position_valid=False,
            north_trusted=False,
            pitch_locked=False,
            body_known=False,
            overlay_version=overlay.version,
        )
        twin = NavigationDigitalTwin(nav_grid, profile, unanchored)
        unstuck = driver.build_unstuck(twin)
        pitch_lock = driver.build_pitch_lock(twin)
        camera = driver.build_camera(twin)
        ground = driver.build_ground_motion(twin)
        step_exec = driver.build_step_executor(twin)

        if north_reset:
            res = unstuck.unstuck(RescueIntent.ANY)
            if not res.confirmed or res.text is RescueText.COOLING:
                failure_code = f"StartupNorthFailed:{res.text.value}"
                driver.log(f"[NavV2] 启动朝北校准未确认: {failure_code}")
                raise NavPlanError(failure_code)

        pitch_res = pitch_lock.lock()
        if not pitch_res.verified:
            failure_code = pitch_res.failure_reason or "PitchUnverified"
            driver.log(f"[NavV2] 俯仰锁顶失败: {failure_code}")
            raise NavPlanError(failure_code)

        # Publish the search itself, including attempts that never get a fix.
        # The unanchored frame has no pose and is never added to the trail.
        _publish_state(twin.current, None, None, 0, "正在定位起点", 0, 0, "Start", coord_state="Locating", force=True)
        # 初始 M 图定位锚点
        permit = anchor_policy.evaluate(0.0, safe_stop=True, north_and_pitch_ready=True)
        if permit is None:
            raise NavPlanError("AnchorUnavailable")
        start_fix = _trusted_fix(anchor_policy, driver, nav_grid, permit, None, writer)
        twin.apply(MotionEvent(twin.current.seq + 1, start_fix.captured_ms, MotionEventKind.FIX, fix=start_fix))
        writer.write_fix_applied(
            seq=twin.current.seq,
            mono_ms=start_fix.captured_ms,
            map_id=cid,
            reason="Start",
            pred_cell=None,
            obs_cell=(start_fix.point.col, start_fix.point.row, start_fix.layer or 0),
            meters_per_cell=spec.meters_per_cell,
            map_opens=anchor_policy.map_opens,
            score=start_fix.score,
        )
        _publish_state(
            twin.current, None, start_fix, anchor_policy.map_opens,
            f"起点已锚定 ({start_fix.point.col:.1f},{start_fix.point.row:.1f})",
            0, 0, "Start", coord_state="Anchored", force=True,
        )

        # Do not serialize the full minimap and GPS history while keys are held.
        # Progress publishes these in-memory samples immediately after release.
        def buffer_prediction(frame: TwinFrame) -> None:
            if frame.phase is MotionPhase.MOVING and frame.position_valid:
                x, y = spec.cell_to_px(frame.state.col, frame.state.row)
                if tracker.record_predicted(x, y, layer=frame.state.layer):
                    writer.record_prediction(frame.state.col, frame.state.row)

        twin.subscribe(buffer_prediction)

        executor = RouteExecutor(
            grid=nav_grid,
            planner=planner,
            overlay=overlay,
            twin=twin,
            driver=driver,
            ground=ground,
            camera=camera,
            anchor_policy=anchor_policy,
            step_executor=step_exec,
            recovery_policy=RecoveryPolicy(),
            writer=writer,
            on_progress=lambda f, p, fx, opens, st, si, stot, sk, pb: _publish_state(
                f, p, fx, opens, st, si, stot, sk, pred_before=pb, force=(fx is not None or p is not None),
            ),
            relock_pitch=lambda: pitch_lock.lock().verified,
        )

        if route:
            origin = spec.clamp_cell(start_fix.point.col, start_fix.point.row, start_fix.layer or 0)
            if origin in island.policy.forbidden:
                raise NavPlanError("UnsupportedStart")
            route.start(origin)
        current_fix: PositionFix | None = start_fix
        while True:
            exec_res = executor.execute(
                route.request(twin.current) if route else island.request(twin.current, goals, target_options),
                initial_fix=current_fix,
                on_arrival=route.arrived if route else None,
                route_changed=route.checkpoint if route else None,
            )
            if isinstance(route, PatrolRoute):
                if not route.finish_leg(exec_res.failure_code):
                    break
                active_plan = None
                current_fix = executor.relocalize_after_work()
                continue
            if not route or (exec_res.failure_code != "RouteChanged" and not (exec_res.succeeded and route.checkpoint())):
                break
            active_plan = None
            current_fix = executor.relocalize_after_work()
        map_opens = exec_res.map_opens
        completed_goals = route.completed if route else exec_res.completed_goals
        arrival_err = exec_res.arrival_error_cells
        if isinstance(route, PatrolRoute):
            arrival_err = None
            success = completed_goals > 0
            if success:
                outcome = "Completed"
            else:
                failure_code = "NoConfirmedTrees"
            status = f"地图伐木巡回结束，已执行 {completed_goals}，未执行 {route.skipped}，开图 {map_opens} 次。"
            driver.log(status)
            _publish_state(twin.current, None, None, map_opens, status, 0, 0, "PatrolEnd", force=True)
            run_result = NavV2RunResult(
                success, eff_mode, island_id=cid, run_id=run_id, completed_goals=completed_goals,
                map_opens=map_opens, reason=failure_code or "ok",
            )
        elif exec_res.succeeded:
            outcome = "Completed"
            _publish_state(
                twin.current, active_plan, None, map_opens,
                f"[NavV2 已到达] 误差 {(arrival_err or 0.0):.2f} 格",
                len(active_plan.segments) if active_plan else 0,
                len(active_plan.segments) if active_plan else 0,
                "AtGoal", coord_state="AtGoal", force=True,
            )
            driver.log(f"[NavV2] 抵达目标，开图 {map_opens} 次，误差 {(arrival_err or 0.0):.2f} 格。")
            run_result = NavV2RunResult(True, eff_mode, island_id=cid, run_id=run_id, completed_goals=completed_goals, map_opens=map_opens, arrival_error_cells=arrival_err, reason="ok")
        else:
            failure_code = exec_res.failure_code or "ExecutionFailed"
            driver.log(f"[NavV2] 执行未完成：{failure_code}")
            run_result = NavV2RunResult(False, eff_mode, island_id=cid, run_id=run_id, completed_goals=completed_goals, map_opens=map_opens, arrival_error_cells=arrival_err, reason=failure_code)
    except NavPlanError as exc:
        failure_code = exc.code
        run_result = NavV2RunResult(False, eff_mode, island_id=cid, run_id=run_id, reason=failure_code)
    except TaskStopped:
        outcome = "Cancelled"
        failure_code = "Cancelled"
        raise
    finally:
        stop_ms = driver.now_ms()
        owned_keys, owned_buttons, in_flight, release_fault = driver.release_all()
        rel_ms = driver.now_ms()
        if eff_mode == "live":
            driver.end_session()
            driver.finish_frames("" if owned_keys or owned_buttons or in_flight or release_fault else failure_code or outcome)
        if release_fault or owned_keys != 0 or owned_buttons != 0 or in_flight != 0:
            outcome = "ReleaseFault"
            failure_code = f"ReleaseFault:keys={owned_keys},buttons={owned_buttons},inFlight={in_flight}"
        writer.write_stopped(
            seq=tracker.sequence,
            stop_at_ms=stop_ms,
            release_at_ms=rel_ms,
            owned_keys=owned_keys,
            owned_buttons=owned_buttons,
            in_flight=in_flight,
            reason=failure_code or outcome, task_outcome=outcome,
        )
        map_opens = anchor_policy.map_opens
        if route is not None:
            completed_goals = route.completed
        writer.write_summary(
            outcome=outcome,
            failure_code=failure_code,
            map_opens=map_opens,
            owned_keys=owned_keys,
            owned_buttons=owned_buttons,
            in_flight=in_flight,
            completed_goals=completed_goals,
            arrival_error_cells=arrival_err,
        )
        writer.close()
        pub.close(
            phase="idle",
            status_text=f"{planet_name} (NavV2 {failure_code or outcome})",
            preserve_path=(eff_mode == "rehearse" and outcome == "Completed"),
            map_opens=map_opens, clear_pose=outcome != "Completed",
        )

    if outcome == "ReleaseFault":
        return NavV2RunResult(
            False, eff_mode, island_id=cid, run_id=run_id,
            completed_goals=completed_goals, map_opens=map_opens,
            arrival_error_cells=arrival_err, reason=failure_code or "ReleaseFault",
            owned_keys=owned_keys, owned_buttons=owned_buttons, in_flight=in_flight,
        )
    return replace(run_result, owned_keys=owned_keys, owned_buttons=owned_buttons, in_flight=in_flight,
                   map_opens=map_opens, completed_goals=completed_goals)


def run_map_patrol(
    driver: NavLiveDriver, kind: str, job: StationJob, *, cache_root: Path | str | None = None,
) -> bool:
    """Only a plan explicitly saved for this task can authorize station work."""
    route: PatrolRoute | None = None
    try:
        route = PatrolRoute(IslandCacheStore(cache_root), kind, job, driver.now_ms, driver.log)
        result = run_nav_v2_goto(driver, route=route, cache_root=cache_root)
        route.finish("completed" if result.succeeded else "failed", "" if result.succeeded else result.reason)
        if not result.succeeded:
            driver.log(f"[{kind}] 巡回中止 · {result.reason}")
        return result.succeeded
    except TaskStopped:
        if route is not None:
            try:
                route.finish("stopped")
            except OSError as exc:
                driver.log(f"巡回停止回执写入失败 · {exc}")
        raise
    except (NavPlanError, OSError, ValueError, KeyError, TypeError) as exc:
        reason = exc.code if isinstance(exc, NavPlanError) else "InvalidRoute"
        driver.log(f"请在「岛屿地图」重新预演并保存巡回计划 · {reason}")
        if route is not None:
            route.finish("failed", reason)
        return False
    except Exception:
        if route is not None:
            route.finish("failed", "StationFailed")
        raise
    finally:
        job.release()


def _locate_desktop_origin(driver: NavLiveDriver, route: LiveRoute, store: IslandCacheStore) -> NavV2RunResult:
    """Map UI only. Never run the pitch, north reset, movement or target-writing paths."""
    island = route.claim_location()
    owner = map_identity(store.root, island.calibration, island.grid.metadata.planet_name)
    pano = store.load_pano(route.island_id)
    if pano is None:
        raise NavPlanError("ScanRequired")
    policy = AnchorPolicy(uses_map=True, threshold_meters=island.profile.anchor_meters)
    permit = policy.evaluate(0.0, safe_stop=True)
    if permit is None:
        raise NavPlanError("AnchorUnavailable")
    try:
        _bind_locator(driver, island, store, pano, owner, route)
        fix = _trusted_fix(policy, driver, island.grid, permit, None)
    finally:
        held = driver.release_all()
        driver.end_session()
    if any(held):
        raise NavPlanError("ReleaseFault")
    route.located(fix.point, island)
    return NavV2RunResult(True, "live", island_id=route.island_id, map_opens=policy.map_opens, reason="located")


def run_desktop_route(
    driver: NavLiveDriver, session_id: str, *, cache_root: Path | str | None = None,
) -> NavV2RunResult:
    """Bind the one-shot pipeline invocation to a versioned desktop request."""
    try:
        store = IslandCacheStore(cache_root)
        route = LiveRoute(store, session_id)
    except NavPlanError as exc:
        return NavV2RunResult(False, "live", reason=exc.code)

    token = map_observations.set(route.observations)
    try:
        if route.locate_only:
            return _locate_desktop_origin(driver, route, store)
        result = run_nav_v2_goto(driver, route=route, cache_root=cache_root)
    except NavPlanError as exc:
        route.report("failed", exc.code)
        return NavV2RunResult(False, "live", island_id=route.island_id, reason=exc.code)
    except TaskStopped:
        try:
            route.report("stopped")
        except OSError as exc:
            driver.log(f"[NavV2] 取消回执写入失败：{exc}")
        raise
    except Exception:
        route.report("failed", "ExecutionFailed")
        raise
    finally:
        map_observations.reset(token)
    route.report("arrived" if result.succeeded else "failed", result.reason)
    return result


__all__ = [
    "run_map_patrol",
    "run_desktop_route",
    "NavV2RunResult",
    "RouteExecutionResult",
    "RouteExecutor",
    "run_nav_v2_goto",
]
