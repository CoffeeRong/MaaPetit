"""Terrain, expiry, confidence and timeline regression checks with deterministic clocks."""
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from maapetit.agent.navigation.nav_events import NavEventWriter
from maapetit.agent.navigation.terrain_cost import TERRAIN_BRIDGE, TERRAIN_WATER_DEEP
from maapetit.agent.navigation.v2_contracts import (
    CellId, FixReason, GridPoint, KeyMask, MotionPhase, NavGoal, Passage, RouteRequest, SegmentKind,
    TwinFrame, TwinState, build_nav_grid_from_weighted,
)
from maapetit.agent.next.l4.nav_executor import run_nav_v2_goto
from maapetit.agent.next.l4.nav_planner import AnchorPolicy, RoutePreRehearsalPlanner, SessionObstacleOverlay
from maapetit.agent.next.l3.nav_twin import MotionProfile
from tests.test_next_nav_v2_core import _make_sample_grid
from tests.test_next_nav_v2_execution import FakeNavLease, FixedLocalizer, NavLiveDriver, NavPerceptionBus, _setup_island_cache


def _plan(terrain, *, distance=2.0):
    grid = build_nav_grid_from_weighted(terrain, map_id="A")
    start = TwinFrame(0, 0, TwinState(2, 5, 0, 0.0, 0.0, 90.0, 0.0, KeyMask.NONE, 0.0), MotionPhase.IDLE)
    planner = RoutePreRehearsalPlanner(MotionProfile(anchor_meters=distance))
    return planner.rehearse(grid, SessionObstacleOverlay(grid).snapshot(),
                            RouteRequest(start=start, goals=(NavGoal(CellId(13, 5, 0), key_target=True),)))


def test_open_roads_use_longer_intervals_but_split_even_unbroken_lines() -> None:
    policy = AnchorPolicy(uses_map=True, anchored=True, threshold_meters=10)
    assert policy.interval(Passage.OPEN) > policy.interval(Passage.ROAD) > policy.interval(Passage.TIGHT)
    before = [policy.interval(p) for p in (Passage.TIGHT, Passage.BANK, Passage.BRIDGE)]
    policy = AnchorPolicy(uses_map=True, anchored=True, threshold_meters=10, steady_heading=True)
    assert policy.interval(Passage.OPEN) == 25 and policy.interval(Passage.ROAD) == 15
    assert before == [policy.interval(p) for p in (Passage.TIGHT, Passage.BANK, Passage.BRIDGE)]
    plan = _plan(_make_sample_grid())
    assert len(plan.anchors) >= 2 and plan.anchors[-1].reason is FixReason.KEY_TARGET
    assert all(segment.length_m <= 3.4 for segment in plan.segments)
    narrow = _make_sample_grid()
    narrow.cost[4, :] = np.inf
    assert len(_plan(narrow).anchors) > len(plan.anchors)


def test_bridge_walks_slowly_without_opening_map_on_bridge() -> None:
    terrain = _make_sample_grid()
    terrain.cost[:, 6:10] = np.inf
    terrain.cost[5, 6:10] = 1.0
    terrain.terrain_code[:, 6:10] = TERRAIN_WATER_DEEP
    terrain.terrain_code[5, 6:10] = TERRAIN_BRIDGE
    plan = _plan(terrain)
    spans = [s for s in plan.segments if s.passage is Passage.BRIDGE]
    assert spans and all(not s.can_anchor_after and s.keys & KeyMask.CTRL and not s.keys & KeyMask.SHIFT for s in spans)
    assert all(not 6 <= f.point.col < 10 for f in plan.anchors)
    assert any(f.point.col == 5 for f in plan.anchors)


def test_step_approach_rechecks_before_the_seam() -> None:
    g = build_nav_grid_from_weighted(_make_sample_grid(with_double_step=True), map_id="step")
    start = TwinFrame(0, 0, TwinState(2,5,0,0,0,90,0,KeyMask.NONE,0), MotionPhase.IDLE)
    plan = RoutePreRehearsalPlanner().rehearse(g, SessionObstacleOverlay(g).snapshot(),
        RouteRequest(start=start, goals=(NavGoal(CellId(10,5,2), key_target=True),)))
    jumps = [i for i, s in enumerate(plan.segments) if s.kind is SegmentKind.DOUBLE_STEP]
    assert jumps and any(a.after_segment < jumps[0] for a in plan.anchors)
    assert not any(a.after_segment == jumps[0] for a in plan.anchors)
    assert any(a.after_segment > jumps[0] for a in plan.anchors)


def test_two_confirmed_contacts_are_required_and_expire_per_cell(tmp_path: Path) -> None:
    now = 100.0
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="a", map_revision="v")
    file = tmp_path / "confirmed.json"
    def open_overlay():
        return SessionObstacleOverlay(grid, persistence_path=file, clock=lambda: now, lifetime_s=10)
    overlay = open_overlay()
    a, b = CellId(2, 5), CellId(3, 5)
    for _ in range(3):
        assert not overlay.report_contact(a, confirmed=False).blocked
    overlay.report_contact(a)
    overlay.crossed((a,))
    overlay.report_contact(a)
    assert not file.exists()
    overlay.report_contact(a)
    now += 5
    overlay.report_contact(b)
    overlay.report_contact(b)
    assert open_overlay().snapshot().blocked == {a,b}
    now += 5
    assert open_overlay().snapshot().blocked == overlay.snapshot().blocked == {b}
    now += 5
    assert not open_overlay().snapshot().blocked
    file.write_text(json.dumps({"a":{"revision":"v","blocked":[[2,5,0]]}}))
    assert not open_overlay().snapshot().blocked


def test_exhausted_map_search_is_not_reopened_by_executor(tmp_path: Path) -> None:
    cache, cid = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    driver = NavLiveDriver(NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=136, target_y=40, cache_root=cache/"islands")
    assert not result.succeeded and result.reason == "AnchorUnavailable"
    assert result.map_opens == driver.map_open_count == 1
    assert not lease.held and not lease.tapped_keys


@pytest.mark.parametrize("weak", [1,2])
def test_weak_fixes_retry_once_and_stop_without_moving(tmp_path: Path, weak: int) -> None:
    cache, cid = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    class Weak(FixedLocalizer):
        def locate(self, *args, **kwargs):
            fix = super().locate(*args, **kwargs)
            return replace(fix, score=0.1) if self.map_open_count <= weak else fix

    driver = NavLiveDriver(bus, localizer=Weak(bus, GridPoint(2,2), layer=0))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=136, target_y=40, cache_root=cache/"islands")
    assert not lease.held
    assert result.succeeded == (weak == 1)
    if weak == 2:
        assert result.reason == "AnchorUnavailable" and result.map_opens == 2
        assert not lease.tapped_keys
    else:
        data = json.loads((cache/"navigation"/"runs"/result.run_id/"replay.json").read_text())
        assert data["positions"] and data["elapsedMs"] == lease.now_ms_val
        assert {"fix", "plan"} <= {e["kind"] for e in data["events"]}


def test_replay_includes_intermediate_plans_and_failure(tmp_path: Path) -> None:
    now = 120
    with NavEventWriter("test", diagnostics_root=tmp_path, clock_ms=lambda: now) as writer:
        writer.write_plan({"origin":[1,2], "segments":[{"endCol":4,"endRow":5}]})
        now += 400
        writer.record_prediction(2, 2)
        writer.write_recovery(seq=1, mono_ms=now, flow_state="WallStop", action="replan",
                              reason="wall", contact_cell=(3,2,0))
        writer.write_plan({"origin":[2,2], "segments":[{"endCol":1,"endRow":5}]})
        now += 150
        writer.write_summary(outcome="Failed", failure_code="NoPath")
    data = json.loads((tmp_path/"test"/"replay.json").read_text())
    assert data["elapsedMs"] == 550 and data["replanCount"] == 1
    assert [e["kind"] for e in data["events"]] == ["plan","collision","replan","failure"]
    assert data["positions"] == [[400,2,2]]



def test_corrected_heading_changes_hold_time_without_changing_distance() -> None:
    from maapetit.agent.next.l3.nav_twin import NavigationDigitalTwin

    terrain = _make_sample_grid()
    grid = build_nav_grid_from_weighted(terrain, map_id="A")
    # Rehearsal faces east. At the next anchor the avatar is looking south.
    segment = _plan(terrain).segments[0]
    start = TwinFrame(0, 0, TwinState(2, 5, 0, 0, 0, 180, 0, KeyMask.NONE, 0), MotionPhase.IDLE)
    twin = NavigationDigitalTwin(grid, MotionProfile(), start)
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    ground = NavLiveDriver(bus).build_ground_motion(twin)
    result = ground.execute_segment(segment)
    assert result.completed and not lease.held
    assert result.held_ms > segment.hold_ms
    assert twin.current.state.col == pytest.approx(segment.expected_end.col)
    assert twin.current.state.row == pytest.approx(segment.expected_end.row)


@pytest.mark.parametrize("recover", [True, False])
def test_snapping_to_target_needs_a_real_fix_before_arrival(tmp_path: Path, recover: bool) -> None:
    cache, cid = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)

    class WrongLayer(FixedLocalizer):
        def locate(self, *args, **kwargs):
            fix = super().locate(*args, **kwargs)
            assert self.map_open_count <= 2
            return fix if recover and self.map_open_count == 2 else replace(fix, layer=3)

    driver = NavLiveDriver(bus, localizer=WrongLayer(bus, GridPoint(2, 2)))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=40, target_y=40, cache_root=cache / "islands")
    assert result.map_opens == 2 and result.succeeded == recover
    if not recover:
        assert result.reason == "ArrivalUnconfirmed" and not result.completed_goals
    assert not lease.held and not lease.tapped_keys

def test_uncertain_detour_is_local_and_cannot_confirm_a_contact(tmp_path):
    now = 0.
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="a", map_revision="v")
    file = tmp_path / "confirmed.json"
    overlay = SessionObstacleOverlay(grid, persistence_path=file, clock=lambda: now)
    cell = CellId(2, 5)
    for _ in range(3):
        overlay.avoid_temporarily(cell)
    assert cell in overlay.snapshot().risk_seconds
    assert not overlay.snapshot().blocked and not file.exists()
    now += 46.
    assert cell not in overlay.snapshot().risk_seconds
    assert not overlay.report_contact(cell).blocked and not file.exists()
