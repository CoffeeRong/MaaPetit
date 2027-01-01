"""Replay navigation through real planners and controllers on a programmed input clock."""
from dataclasses import replace
import json
import math
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.nav_evidence import MarkerEvidence, NavigationFrames
from maapetit.agent.navigation.v2_contracts import (
    CellId, FixReason, GridPoint, GroundFlowObservation, KeyMask, MotionPhase, NavEdge,
    NavPlanError, RouteSegment, SegmentKind, TwinFrame, TwinState, build_nav_grid_from_weighted,
)
from maapetit.agent.next.l1 import runtime_adapter
from maapetit.agent.next.l2.nav_localizer import MapLocalizationContext, TwoStageMapLocalizer
from maapetit.agent.next.l3.nav_executors import StepExecutorOptions, StepSequenceExecutor
from maapetit.agent.next.l3.nav_twin import MotionProfile, NavigationDigitalTwin
from maapetit.agent.next.l4.nav_executor import run_nav_v2_goto
from maapetit.agent.task_control import TaskStopped
from tests.test_next_nav_adaptive import _plan
from tests.test_next_nav_v2_core import _make_sample_grid
from tests.test_next_nav_v2_execution import (
    FakeNavLease, FixedLocalizer, NavLiveDriver, NavPerceptionBus, ScriptedPromptObserver,
    _setup_island_cache,
)


def test_motion_wait_releases_before_task_clock_can_pause(monkeypatch):
    from maapetit.agent.navigation import controller

    elapsed = 0.
    pressed = set()
    binding = SimpleNamespace(kind="key", code=87)
    device = SimpleNamespace(
        bindings={"forward": binding}, held=pressed,
        _down=lambda key: pressed.add(key.code),
        release_key=lambda key, strict: pressed.remove(key),
        poll_input_focus=lambda: elapsed < .035,
    )
    monkeypatch.setattr(controller, "ForegroundInput", lambda *args, **kwargs: device)

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    clock = SimpleNamespace(perf_counter=lambda: elapsed, sleep=advance)
    monkeypatch.setattr(runtime_adapter, "time", clock)
    # No pausable runtime.sleep is available during a key lease.
    lease = runtime_adapter.RuntimeNavInput(SimpleNamespace(stopped=False, controller=None))
    assert not lease.tap_key_mask(KeyMask.W, 480.)
    assert not pressed and .035 <= elapsed <= .055
    device.poll_input_focus = lambda: True
    assert lease.focus_lost and not lease.key_down_mask(KeyMask.W) and not pressed


def test_only_valid_arrow_can_bind_identity_and_recovery_origin(tmp_path):
    hints = []
    search = []
    samples = iter([("路人", -90.), ("本人", 56.), ("路人", 72.), ("本人", 88.)])

    class Input(FakeNavLease):
        def locate_on_map(self, *args, **kwargs):
            hints.append((kwargs["self_name"], kwargs["predicted_xy"]))
            search.append(kwargs["search_hint"])
            name, x = next(samples)
            return SimpleNamespace(discovered_name=name, x=x, y=88., z=0., confidence=.9, source="arrow",
                                   captured_ms=bus.now_ms())

    bus = NavPerceptionBus(Input())
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="identity")
    context = MapLocalizationContext(np.zeros((192, 256, 3), np.uint8), {}, tmp_path, "map", "星球")
    locator = TwoStageMapLocalizer(bus, replace(context, search_hint=(32., 70.)))
    assert locator.locate(grid, FixReason.START) is None
    assert locator.locate(grid, FixReason.START) is not None
    assert locator.locate(grid, FixReason.RECOVERY, predicted=GridPoint(11., 6.)) is None
    assert locator.locate(grid, FixReason.RECOVERY, predicted=GridPoint(12., 6.)) is not None
    assert hints == [("", None), ("", None), ("本人", (56., 88.)), ("本人", (56., 88.))]
    assert search == [(32., 70.), None, None, None]


class TimedInputs(FakeNavLease):
    def __init__(self, cost=15, fault=""):
        super().__init__()
        self.cost = cost
        self.fault = fault
        self.presses = []
        self.alignments = []
        self.captures = 0

    def capture_motion_frame(self, deadline_ms):
        self.captures += 1
        self.focus_lost = self.fault == "focus"
        self.stopped = self.fault == "stop"
        if self.fault == "missing":
            return None
        if self.fault != "late" and self.now_ms_val + self.cost >= deadline_ms:
            self.now_ms_val = max(self.now_ms_val, deadline_ms)
            return None
        self.now_ms_val += self.cost
        return self.capture_frame()

    def key_down_mask(self, keys):
        self.presses.append(keys)
        return self.fault != "reject" and super().key_down_mask(keys)

    def tap_key_mask(self, keys, hold_ms=55.):
        self.alignments.append((keys, hold_ms))
        return super().tap_key_mask(keys, hold_ms)


class OpticalFlow:
    def __init__(self, lease, wall_at=0):
        self.lease = lease
        self.wall_at = wall_at
        self.intervals = []

    def reset(self, frame):
        self.intervals.clear()

    def observe(self, frame, *, dt_seconds, move_keys):
        self.intervals.append(dt_seconds)
        forward = 0.0 if len(self.lease.presses) == self.wall_at else 0.12
        return GroundFlowObservation(frame is not None, forward, 0., dt_seconds, 5)


def _motion(lease):
    terrain = _make_sample_grid()
    grid = build_nav_grid_from_weighted(terrain, map_id="latency")
    start = TwinFrame(0, 0, TwinState(2, 5, 0, 0, 0, 90, 0, KeyMask.NONE, 0), MotionPhase.IDLE)
    twin = NavigationDigitalTwin(grid, MotionProfile(), start)
    flow = OpticalFlow(lease)
    bus = NavPerceptionBus(lease, flow_estimator=flow, clock_ms=lambda: lease.now_ms_val)
    ground = NavLiveDriver(bus).build_ground_motion(twin)
    return twin, ground, _plan(terrain, distance=9).segments[0], flow, bus


@pytest.mark.parametrize("cost", [0, 15, 40, 100, 4000])
def test_sampling_shares_key_deadline_and_drift_is_per_hold(cost):
    lease = TimedInputs(cost)
    twin, ground, segment, flow, _ = _motion(lease)
    result = ground.execute_segment(segment)
    assert result.completed and not lease.held and not result.overran
    assert result.held_ms == math.ceil(result.target_ms)
    assert result.samples and result.samples == lease.captures
    assert twin.current.state.col == pytest.approx(segment.expected_end.col)
    assert twin.current.state.estimated_drift_cells == pytest.approx(segment.drift_after_cells)
    if cost < 1000:
        assert flow.intervals[0] == pytest.approx((90 + cost) / 1000)


@pytest.mark.parametrize("fault", ["stop", "focus", "late", "reject"])
def test_ground_handles_interruption_and_measures_blocking_backend(fault):
    lease = TimedInputs(2500 if fault == "late" else 10, fault)
    twin, ground, segment, _, _ = _motion(lease)
    if fault in ("reject", "stop"):
        with pytest.raises(TaskStopped if fault == "stop" else NavPlanError):
            ground.execute_segment(segment)
    else:
        result = ground.execute_segment(segment)
        if fault == "focus":
            assert result.paused_for_focus and not result.completed
        else:
            assert result.overran and result.held_ms > result.target_ms
            assert twin.current.state.col > segment.expected_end.col
    assert not lease.held and ground.inputs_released


def _live(tmp_path, lease, observe, *, start=GridPoint(2., 5.), wall=0, goal=13):
    cache, cid = _setup_island_cache(tmp_path)
    bus = NavPerceptionBus(lease, flow_estimator=OpticalFlow(lease, wall), clock_ms=lambda: lease.now_ms_val)

    class Replay(FixedLocalizer):
        def locate(self, *args, **kwargs):
            assert not lease.held
            fix = super().locate(*args, **kwargs)
            assert self.map_open_count < 20
            return observe(self.map_open_count, fix)

    loc = Replay(bus, start)
    result = run_nav_v2_goto(NavLiveDriver(bus, localizer=loc), island_id=cid, target_x=goal * 16 + 8,
                             target_y=88, cache_root=cache / "islands")
    folder = cache / "navigation/runs" / result.run_id
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text("utf8").splitlines()]
    snap = json.loads((cache / "runtime/minimap_state.json").read_text("utf8"))
    gps = snap["gps"]
    assert result.map_opens == loc.map_open_count == gps["map_opens"]
    assert len(gps["observed_fixes"]) == sum(e["event"] == "FixApplied" for e in events)
    assert gps["last_fix_at_ms"] > 0
    assert not lease.held and not snap["active"] and not result.owned_keys
    if not result.succeeded:
        assert not snap["pose"] and not result.completed_goals
    return result, events


@pytest.mark.parametrize("yaw", [0., 90., 180., 269.])
def test_north_alignment_and_short_checkpoint_precede_long_hold(tmp_path, yaw):
    lease = TimedInputs()
    result, events = _live(tmp_path, lease, lambda i, fix: replace(fix, body_yaw_deg=yaw) if i == 2 else fix)
    assert result.succeeded and lease.alignments[0] == (KeyMask.W, 60.)
    assert lease.presses[0] == KeyMask.D
    checks = [e for e in events if e["event"] == "CameraCheck"]
    assert checks[0]["source"] == "ForwardArrow" and checks[0]["cameraDeg"] == yaw
    assert checks[1]["source"] == "Displacement"
    assert 3. <= checks[1]["observedCells"] <= 4.1
    assert result.map_opens == 4


@pytest.mark.parametrize("arrow,ok", [(131., True), (90., False)])
def test_first_heading_correction_requires_arrow_matching_displacement(tmp_path, arrow, ok):
    lease = TimedInputs()

    def observe(i, fix):
        return replace(fix, point=GridPoint(4.4, 7.1), body_yaw_deg=arrow) if i == 3 else fix

    result, events = _live(tmp_path, lease, observe)
    retries = [e for e in events if e["event"] == "CameraCheck" and e["source"] == "NorthRetry"]
    assert len(retries) == int(ok)
    assert result.succeeded == ok
    if not ok:
        assert result.reason == "HeadingMismatch" and len(lease.presses) == 1


@pytest.mark.parametrize("variant", ["no_identity", "wrong_direction", "stationary", "off_layer", "stale"])
def test_bad_alignment_never_commits_to_long_leg(tmp_path, variant):
    lease = TimedInputs()

    def observe(i, fix):
        if i == 2 and variant == "no_identity":
            return None
        if i == 2 and variant == "off_layer":
            return replace(fix, layer=1)
        if i >= 2 and variant == "stale":
            return replace(fix, captured_ms=0)
        if i == 3:
            return replace(fix, point=GridPoint(2, 8 if variant == "wrong_direction" else 5))
        return fix

    result, _ = _live(tmp_path, lease, observe)
    assert not result.succeeded and len(lease.presses) <= 1
    assert result.reason in ("AnchorUnavailable", "HeadingMismatch", "HeadingUnconfirmed")


@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("missing_from", [1, 2])
def test_no_arrow_never_uses_movement_to_find_direction(tmp_path, safe, missing_from):
    lease = TimedInputs()

    def observe(i, fix):
        if i < missing_from:
            return fix
        if i == 3 and safe:
            return replace(fix, point=GridPoint(8., 5.), body_yaw_deg=None)
        return replace(fix, body_yaw_deg=None)

    result, events = _live(tmp_path, lease, observe, start=GridPoint(6 if safe else 2, 5))
    assert not result.succeeded and result.reason == "HeadingUnconfirmed"
    assert not lease.presses and result.map_opens <= missing_from + 1
    assert lease.alignments == ([(KeyMask.W, 60.)] if missing_from == 2 else [])
    assert not any(e["event"] == "CameraCheck" for e in events)


@pytest.mark.parametrize("hidden", [1, 2])
@pytest.mark.parametrize("change", ["none", "shift", "floor"])
def test_one_missing_pointer_can_only_recover_at_rest_on_same_floor(tmp_path, hidden, change):
    lease = TimedInputs()
    observations = []

    def observe(i, fix):
        observations.append((len(lease.alignments), len(lease.presses)))
        if i == hidden:
            return replace(fix, body_yaw_deg=None)
        if i == hidden + 1:
            if change == "shift":
                return replace(fix, point=GridPoint(8., 5.))
            if change == "floor":
                return replace(fix, layer=1)
        return fix

    result, _ = _live(tmp_path, lease, observe, start=GridPoint(6., 5.))
    assert observations[hidden-1] == observations[hidden] == (hidden-1, 0)
    assert result.succeeded == (change == "none")
    assert all(ms == 60. for _, ms in lease.alignments)
    if change != "none":
        assert not lease.presses


@pytest.mark.parametrize("kind", ["loss", "off_path", "on_path"])
def test_contact_needs_position_before_obstacle_or_replan(tmp_path, kind):
    lease = TimedInputs()

    def observe(i, fix):
        if i == 4:
            if kind == "loss":
                return None
            return replace(fix, point=GridPoint(7., 6. if kind == "off_path" else 5.))
        return fix

    result, events = _live(tmp_path, lease, observe, wall=2, goal=14)
    recovery, = [e for e in events if e["event"] == "Recovery"]
    assert recovery["flow"] == "WallStop"
    if kind == "loss":
        assert result.reason == "AnchorUnavailable" and not result.succeeded
        assert recovery["action"] == "Stop" and len(lease.presses) == 2
    else:
        assert result.succeeded
        assert recovery["action"] == ("RetreatAndReplan" if kind == "on_path" else "ReplanFromFix")
        assert recovery["retreat"] == ([6, 5, 0] if kind == "on_path" else None)
        assert lease.alignments.count((KeyMask.W, 60.)) == 2
    assert recovery["contact"] == ([8, 5, 0] if kind == "on_path" else None)


@pytest.mark.parametrize("error,layer,ok", [(0.84, 0, True), (0.86, 0, False), (0., 2, False), (None, 0, False)])
def test_arrival_requires_fresh_in_layer_fix(tmp_path, error, layer, ok):
    def observe(i, fix):
        if fix.reason is FixReason.KEY_TARGET or i >= 4:
            return replace(fix, point=GridPoint(13 + error, 5.), layer=layer) if error is not None else None
        return fix

    result, _ = _live(tmp_path, TimedInputs(), observe)
    assert result.succeeded == ok


@pytest.mark.parametrize("fault", ["focus", "stop", "late", "missing", "never", "no_dark", "no_relit", "single", "double"])
def test_jump_does_not_press_on_stale_prompt_or_invent_a_landing(fault):
    lease = TimedInputs(2300 if fault == "late" else 5, fault)
    twin, _, _, _, _ = _motion(lease)
    seq = {"single": [True, False], "double": [True, False, True, False],
           "never": [False], "no_dark": [True] * 100}.get(fault, [True, False])
    bus = NavPerceptionBus(lease, prompt_observer=ScriptedPromptObserver(seq), clock_ms=lambda: lease.now_ms_val)
    count = 2 if fault in ("double", "no_relit") else 1
    edges = tuple(NavEdge(CellId(2+i, 5, i), CellId(3+i, 5, i+1), .6, SegmentKind.SINGLE_STEP) for i in range(count))
    segment = RouteSegment(SegmentKind.DOUBLE_STEP if count == 2 else SegmentKind.SINGLE_STEP,
                           KeyMask.D, edges, 0., 1500., 1.5, twin.current.state, .1, False)
    step = StepSequenceExecutor(bus, twin, options=StepExecutorOptions(poll_interval_s=.03))
    if fault in ("stop", "focus"):
        with pytest.raises(TaskStopped if fault == "stop" else NavPlanError):
            step.execute_segment(segment)
    else:
        result = step.execute_segment(segment)
        assert result.map_opens == 0
        assert result.succeeded == (fault in ("single", "double"))
        assert twin.current.state.layer == (count if result.succeeded else 0)
    expected = {"single": 1, "double": 2, "no_dark": 1, "no_relit": 1}.get(fault, 0)
    assert lease.tapped_keys == [KeyMask.SPACE] * expected and not lease.held


@pytest.mark.parametrize("landing", [0, 1, 2, "weak_approach"])
def test_double_step_checks_actual_layer_before_arrival(tmp_path, landing):
    cache, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(cache / "islands")
    store.save_grid(cid, _make_sample_grid(with_double_step=True))
    lease = TimedInputs()
    bus = NavPerceptionBus(
        lease, prompt_observer=ScriptedPromptObserver([True, False, True, False]),
        flow_estimator=OpticalFlow(lease), clock_ms=lambda: lease.now_ms_val,
    )
    observations = []

    class StepLocalizer(FixedLocalizer):
        def locate(self, *args, **kwargs):
            assert not lease.held
            fix = super().locate(*args, **kwargs)
            taps = lease.tapped_keys.count(KeyMask.SPACE)
            observations.append((taps, fix.point.col))
            if landing == "weak_approach":
                assert not taps, observations
                return replace(fix, score=.64) if self.map_open_count > 2 else fix
            return replace(fix, layer=landing, elevation_m=landing * .6) if taps else fix

    driver = NavLiveDriver(bus, localizer=StepLocalizer(bus, GridPoint(2., 5.)))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=168, target_y=88, cache_root=store.root)
    assert not lease.held and not result.owned_keys
    if landing == "weak_approach":
        assert round(observations[-1][1]) in (4, 5), observations
        assert result.reason == "StepUnconfirmed" and KeyMask.SPACE not in lease.tapped_keys
        return
    assert lease.tapped_keys.count(KeyMask.SPACE) == 2
    assert all(taps != 1 for taps, _ in observations)
    assert any(taps == 2 for taps, _ in observations)
    if landing == 2:
        assert result.succeeded and result.completed_goals == 1
    else:
        assert result.reason == "StepUnconfirmed" and not result.completed_goals


def test_marker_evidence_masks_before_cropping_and_only_persists_on_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("MAAPETIT_DATA_DIR", str(tmp_path))
    image = np.full((720, 1280, 3), 201, np.uint8)
    dest = tmp_path / "debug" / "map-location"
    box = (1200, 650, 40, 20)
    disabled = MarkerEvidence()
    disabled.remember(image, box, "overview")
    disabled.save("no_marker")
    assert not dest.exists()
    prefs = tmp_path / "config"
    prefs.mkdir()
    (prefs / "maa_option.json").write_text('{"save_draw":true}', encoding="utf8")
    (prefs / "mxu-MaaPetit.json").write_text('{"settings":{"devMode":true}}', encoding="utf8")
    evidence = MarkerEvidence()
    evidence.remember(image, box, "overview")
    assert not dest.exists()
    evidence.save("no_marker")
    saved = cv2.imdecode(np.fromfile(next(dest.glob("*-overview.png")), np.uint8), cv2.IMREAD_COLOR)
    assert saved.shape == (100, 140, 3) and saved[:80].min() == 201 and not saved[80:].any()
    assert image.min() == 201


def test_navigation_evidence_requires_opt_in_masks_uid_and_flushes_after_release(tmp_path, monkeypatch):
    monkeypatch.setenv("MAAPETIT_DATA_DIR", str(tmp_path))
    folder = tmp_path / "run"
    prefs = tmp_path / "config"
    prefs.mkdir()
    assert NavigationFrames.open(folder) is None
    (prefs / "maa_option.json").write_text('{"save_draw":true}', encoding="utf8")
    assert NavigationFrames.open(folder) is None
    (prefs / "mxu-MaaPetit.json").write_text('{"settings":{"devMode":true}}', encoding="utf8")
    frames = NavigationFrames.open(folder)
    assert frames is not None
    image = np.full((360, 640, 3), 202, np.uint8)
    frames.remember("Moving", image, 500)
    frames.remember("Moving", image, 600)
    assert not folder.exists()
    frames.flush()
    dest = folder / "frames"
    index = json.loads((dest / "index.json").read_text("utf8"))
    assert len(index) == 1 and index[0]["monoMs"] == 500
    saved = cv2.imdecode(np.fromfile(dest / index[0]["file"], np.uint8), cv2.IMREAD_COLOR)
    assert saved[-5:, -40:].max() == 0 and saved[:10, :10].min() > 180
    assert image.min() == 202

@pytest.mark.parametrize("shift", [0.08, 0.7])
def test_weak_wall_fix_requires_agreement_after_facing_before_retreat(tmp_path, shift):
    lease = TimedInputs()

    def observe(i, fix):
        if i in (4, 5):
            return replace(fix, point=GridPoint(7. + (shift if i == 5 else 0.), 5.), score=.64)
        return fix

    result, events = _live(tmp_path, lease, observe, wall=2, goal=14)
    recovery, = [e for e in events if e["event"] == "Recovery"]
    if shift < .25:
        assert recovery["action"] == "RetreatAndReplan" and recovery["retreat"] == [6, 5, 0]
        assert result.succeeded
    else:
        assert result.reason == "AnchorUnavailable" and recovery["action"] == "Stop"
        assert len(lease.presses) == 2


@pytest.mark.parametrize("progress,lateral,arrow,score,expected", [
    (1.14, -.17, 80., .92, True), (1.15, .21, 92., .92, True),
    (.05, 0., 90., .63, False), (.82, 0., 90., .64, False),
    (1.2, 0., 270., .95, False), (1.0, .75, 90., .95, False),
    (1.2, 0., None, .95, False), (1.2, 0., 90., .62, False),
])
def test_short_progress_requires_independent_alignment_before_local_detour(
    tmp_path, progress, lateral, arrow, score, expected,
):
    lease = TimedInputs()

    def observe(i, fix):
        if i == 3:
            return replace(fix, point=GridPoint(4.+progress, 5.+lateral), score=score, body_yaw_deg=arrow)
        return fix

    result, events = _live(tmp_path, lease, observe, start=GridPoint(4., 5.), goal=14)
    assert not any(e.get("source") == "NorthRetry" for e in events)
    recovery = [e for e in events if e["event"] == "Recovery"]
    if expected:
        assert result.succeeded and len(recovery) == 1
        assert recovery[0]["action"] == "RetreatAndReplan"
        assert recovery[0]["retreat"] == [4, 5, 0]
        assert not (tmp_path/"cache/navigation/learned_obstacles.json").exists()
    else:
        assert result.reason == "AnchorUnavailable" and len(lease.presses) == 1
        assert not recovery


@pytest.mark.parametrize("direction", [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)])
def test_contact_exit_is_invariant_to_key_splits_and_rejects_broken_traces(direction):
    from maapetit.agent.next.l3.nav_executors import GroundTrace

    plan = _plan(_make_sample_grid(), distance=9.)
    dx, dy = direction
    kind = SegmentKind.AXIS if not (dx and dy) else SegmentKind.DIAGONAL45
    points = [CellId(7+dx*i, 7+dy*i, 0) for i in range(6)]
    edges = tuple(NavEdge(a, b, .6*math.hypot(dx, dy), kind) for a, b in zip(points, points[1:]))

    def span(steps):
        return replace(plan.segments[0], kind=kind, edges=steps)

    for cut in range(1, len(edges)):
        first, last = span(edges[:cut]), span(edges[cut:])
        trace = GroundTrace()
        trace.record(first)
        assert trace.exit_after_progress(points[0], points[cut]) is None
        assert trace.approach() == (edges[0] if cut == 1 and kind is SegmentKind.AXIS else None)
        trace.record(last)
        assert trace.approach() is None
        for i, point in enumerate(points):
            expected = edges[i] if 0 < i < len(edges) else None
            assert trace.exit_after_progress(points[0], point) == expected
        assert trace.exit_after_progress(points[0], CellId(7+dy, 7-dx, 0)) is None
        loop = GroundTrace()
        loop.record(first)
        loop.record(first)
        loop.record(last)
        assert loop.exit_after_progress(points[0], points[cut]) is None
        late = GroundTrace()
        late.record(first, overran=True)
        assert late.approach() is None
        late.record(last)
        assert late.exit_after_progress(points[0], points[cut]) is None
        assert not late.can_calibrate()
        # Missing holds, a turn, an unverified stair and a repeated passage
        # invalidate the evidence even if the reported point lies on the line.
        for invalid in (replace(first, kind=SegmentKind.STAIR), span(first.edges[:-1]),
                        span((replace(edges[0], dst=CellId(8, 9, 0)), *first.edges[1:])),
                        span((*first.edges, *first.edges))):
            bad = GroundTrace()
            bad.record(invalid)
            bad.record(last)
            assert bad.exit_after_progress(points[0], points[cut]) is None


def test_unreachable_goal_from_a_fresh_confirmed_cell_does_not_reopen_the_map(tmp_path):
    cache, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(cache / "islands")
    weighted = store.load_grid(cid)
    weighted.cost[:, 8] = np.inf
    store.save_grid(cid, weighted)
    lease = TimedInputs()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    driver = NavLiveDriver(bus, localizer=FixedLocalizer(bus, GridPoint(4., 5.)))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=216, target_y=88, cache_root=cache / "islands")
    assert result.reason == "NoPath" and result.map_opens == 1
    assert not lease.presses and not lease.held


@pytest.mark.parametrize("when", ["before_pitch", "first_fix", "alignment", "arrival"])
@pytest.mark.parametrize("change", ["map", "edits", "identity"])
def test_live_admission_rejects_changed_snapshot_at_action_boundaries(tmp_path, monkeypatch, change, when):
    from maapetit.agent.navigation.map_nameplate import save_nameplate

    cache, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(cache / "islands")
    lease = TimedInputs()
    bus = NavPerceptionBus(lease, flow_estimator=OpticalFlow(lease), clock_ms=lambda: lease.now_ms_val)

    def mutate():
        if change == "map":
            store.save_meta(cid, (store.load_meta(cid) or {}) | {"map_revision": "elsewhere"})
        elif change == "edits":
            store.save_overrides(cid, {"revision": 1})
        else:
            save_nameplate(store.root, "PlayerTwo")

    if when == "before_pitch":
        read = IslandCacheStore.load_pano

        def race(self, key):
            pano = read(self, key)
            mutate()
            return pano

        monkeypatch.setattr(IslandCacheStore, "load_pano", race)

    class Replay(FixedLocalizer):
        def locate(self, *args, **kwargs):
            fix = super().locate(*args, **kwargs)
            if self.map_open_count == {"first_fix": 1, "alignment": 2, "arrival": 4}.get(when):
                mutate()
            return fix

    driver = NavLiveDriver(bus, localizer=Replay(bus, GridPoint(2, 5)))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=216, target_y=88, cache_root=store.root)
    assert not result.succeeded and not result.completed_goals and not lease.held
    assert result.reason == "MapChanged"
    if when == "before_pitch":
        assert not lease.camera_log
    if when in ("first_fix", "before_pitch"):
        assert not lease.alignments
    if when != "arrival":
        assert not lease.presses


def test_bound_driver_cannot_bypass_missing_photographic_scan(tmp_path):
    cache, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(cache / "islands")
    store.save_meta(cid, (store.load_meta(cid) or {}) | {"map_source": "game_cache"})
    lease = TimedInputs()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    driver = NavLiveDriver(bus, localizer=FixedLocalizer(bus, GridPoint(2, 5)))
    result = run_nav_v2_goto(driver, island_id=cid, target_x=216, target_y=88, cache_root=store.root)
    assert not result.succeeded and result.reason == "ScanRequired"
    assert not lease.camera_log and not lease.presses and not lease.alignments and not lease.held


@pytest.mark.parametrize("stage", ["down", "up", "release", "stopped", "focus"])
@pytest.mark.parametrize("ordinal", [1, 2])
def test_input_fault_during_combined_keys_drains_all_owned_bindings(monkeypatch, stage, ordinal):
    from maapetit.agent.navigation import controller

    host = SimpleNamespace(stopped=False, controller=None)
    held, actions = set(), []
    focused = True
    ups = 0

    def down(key):
        nonlocal focused
        held.add(key.code)
        actions.append(key.code)
        if len(actions) == ordinal:
            if stage == "focus":
                focused = False
            elif stage == "stopped":
                host.stopped = True
            elif stage == "down":
                raise OSError("posted but rejected")

    def up(key, strict):
        nonlocal ups
        ups += 1
        if ups == ordinal and stage in ("up", "release"):
            if stage == "release":
                raise TaskStopped("stop on release")
            raise OSError("lost acknowledgement")
        held.discard(key)

    device = SimpleNamespace(
        held=held, buttons=set(), _down=down,
        bindings={n: SimpleNamespace(kind="key", code=k) for n, k in (("forward", 87), ("left", 65))},
        release_key=up, poll_input_focus=lambda: focused, release=held.clear,
    )
    monkeypatch.setattr(controller, "ForegroundInput", lambda *args, **kwargs: device)
    lease = runtime_adapter.RuntimeNavInput(host)
    chord = KeyMask.W | KeyMask.A
    if stage == "down":
        with pytest.raises(OSError):
            lease.key_down_mask(chord)
    elif stage == "stopped":
        with pytest.raises(TaskStopped):
            lease.key_down_mask(chord)
    elif stage == "focus":
        assert not lease.key_down_mask(chord)
    elif stage == "up":
        assert lease.key_down_mask(chord)
        assert not lease.key_up_mask(chord)
        assert lease.read_ownership().release_fault
        assert not lease.key_down_mask(KeyMask.W)
    else:
        assert lease.key_down_mask(chord)
        with pytest.raises(TaskStopped):
            lease.release_all()
        assert not held and lease.read_ownership().release_fault
    assert len(actions) == (2 if stage in ("up", "release") else ordinal)
    if stage not in ("up", "release"):
        assert not held
    status = lease.release_all()
    assert not held and not status.owned_keys and not status.owned_buttons and not status.in_flight
    assert status.release_fault == (stage in ("up", "release"))


@pytest.mark.parametrize("start_here", [True, False])
@pytest.mark.parametrize("score", [.60, .64, .69999, .70])
def test_only_a_reliable_fix_confirms_a_key_target(tmp_path, start_here, score):
    lease = TimedInputs()

    def observe(i, fix):
        if start_here or i >= 4:
            return replace(fix, score=score, error_cells=.65 if score < .7 else .25)
        return fix

    result, events = _live(tmp_path, lease, observe, goal=2 if start_here else 13)
    assert result.succeeded == (score >= .7)
    if start_here:
        assert not lease.presses and not lease.alignments
    assert result.map_opens <= (3 if start_here else 5)
    if not result.succeeded:
        assert not any(event.get("to") == "AtGoal" for event in events)


def test_moderate_start_needs_corroboration_before_an_open_stride(tmp_path):
    def observe(i, fix):
        if i <= 3:
            assert not lease.presses and not lease.alignments
        if i <= 2:
            return replace(fix, score=.64, error_cells=.65)
        return fix

    lease = TimedInputs()
    result, events = _live(tmp_path, lease, observe)
    assert result.succeeded
    assert any(e["event"] == "CameraCheck" and e["source"] == "Displacement" for e in events)


def test_impossible_floor_on_final_fix_cannot_be_replaced_by_a_replan(tmp_path):
    lease = TimedInputs()

    def observe(i, fix):
        if fix.reason is FixReason.KEY_TARGET:
            return replace(fix, layer=fix.layer + 1)
        return fix

    result, _ = _live(tmp_path, lease, observe)
    assert not result.succeeded and not result.completed_goals


@pytest.mark.parametrize("down", [False, True])
@pytest.mark.parametrize("start,fault", [
    (2., "none"), (2., "approach"), (2., "landing"), (2., "shift"), (2., "other_floor"), (6., "none"),
])
def test_stairs_need_two_reliable_endpoints_before_next_hold(tmp_path, down, start, fault):
    cache, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(cache / "islands")
    terrain = _make_sample_grid()
    height = terrain.terrain.height
    height[:, 6] = .16
    height[:, 7] = .44
    height[:, 8:] = .60
    if down:
        height[:] = .60 - height
    store.save_grid(cid, terrain)
    lease = TimedInputs()
    bus = NavPerceptionBus(lease, flow_estimator=OpticalFlow(lease), clock_ms=lambda: lease.now_ms_val)
    observed = []

    class Stairs(FixedLocalizer):
        def locate(self, *args, **kwargs):
            assert not lease.held
            fix = super().locate(*args, **kwargs)
            col = round(fix.point.col)
            observed.append((col, len(lease.presses)))
            level = int((col >= 7) != down)
            if fault == "other_floor" and col == 7:
                level += 3
            if fault == "shift" and col == 7:
                fix = replace(fix, point=GridPoint(11., 5.))
            if col == {"approach": 6, "landing": 7}.get(fault):
                fix = replace(fix, score=.65, error_cells=.65)
            return replace(fix, layer=level, elevation_m=level * .6)

    loc = Stairs(bus, GridPoint(start, 5.))
    result = run_nav_v2_goto(NavLiveDriver(bus, localizer=loc), island_id=cid, target_x=216,
                             target_y=88, cache_root=cache / "islands")
    assert not lease.held and KeyMask.SPACE not in lease.tapped_keys
    assert result.succeeded == (fault == "none"), (result, observed)
    assert 6 in dict(observed)
    if fault != "approach":
        assert 7 in dict(observed)
    if fault != "none":
        assert not result.completed_goals
        assert len(lease.presses) == dict(observed)[6 if fault == "approach" else 7]


@pytest.mark.parametrize("weak_from", [1, 2])
@pytest.mark.parametrize("yaw", [None, 87.])
@pytest.mark.parametrize("score,error", [(.6, .65), (.64, .65), (.69999, .25), (.95, .66)])
def test_uncertain_reference_never_authorizes_probe_camera_or_stride(tmp_path, weak_from, yaw, score, error):
    lease = TimedInputs()

    def observe(i, fix):
        return replace(fix, score=score, error_cells=error, body_yaw_deg=yaw) if i >= weak_from else fix

    result, events = _live(tmp_path, lease, observe, start=GridPoint(6., 5.))
    assert not result.succeeded and result.reason == "AnchorUnavailable"
    assert result.map_opens <= 4
    assert lease.alignments == ([(KeyMask.W, 60.)] if weak_from == 2 else [])
    assert not lease.presses
    assert not any(e["event"] == "CameraCheck" for e in events)


@pytest.mark.parametrize("fault", ["none", "floor", "shift"])
def test_stationary_confirmation_must_belong_to_the_same_start(tmp_path, fault):
    lease = TimedInputs()
    inputs = []

    def observe(i, fix):
        inputs.append((len(lease.alignments), len(lease.presses)))
        if i == 1:
            return replace(fix, score=.64, error_cells=.65)
        if i == 2:
            if fault == "shift":
                return replace(fix, point=GridPoint(7.1, 5.))
            if fault == "floor":
                return replace(fix, layer=1)
        return fix

    result, _ = _live(tmp_path, lease, observe, start=GridPoint(6., 5.))
    assert inputs[:2] == [(0, 0), (0, 0)]
    assert result.succeeded == (fault == "none")
    if fault != "none":
        assert result.reason == "AnchorUnavailable" and not lease.alignments and not lease.presses
