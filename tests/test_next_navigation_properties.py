"""Executable contracts at the boundary between an observation and permission to move."""
from __future__ import annotations

from dataclasses import replace
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.navigation.v2_contracts import (
    CellId, FixReason, GridPoint, NavPlanError, Passage, PositionFix, RoutePolicy, SegmentKind,
    Suppression, Surface, build_nav_grid_from_weighted,
)
from maapetit.agent.next.l2.nav_localizer import MapLocalizationContext, TwoStageMapLocalizer
from maapetit.agent.next.l3.nav_heading import HeadingGuard
from maapetit.agent.navigation.start_clearance import can_face
from maapetit.agent.next.l3.nav_twin import MotionProfile
from maapetit.agent.next.l4.nav_executor import _trusted_fix
from maapetit.agent.next.l4.nav_planner import AnchorPolicy, SessionObstacleOverlay, TimeCostSearch
from tests.test_next_nav_v2_core import _make_sample_grid


def test_permit_truth_table_and_single_consumption():
    for safe, ready, known, goal, fault, far, opens in product((False, True), repeat=7):
        for bits in range(128):
            policy = AnchorPolicy(anchored=known, uses_map=opens)
            permit = policy.evaluate(
                1000 if far else 0, safe_stop=safe, north_and_pitch_ready=ready,
                key_target=CellId(1, 1) if goal else None, suppressed=Suppression(bits), confirmed_fault=fault,
            )
            assert bool(permit) == (safe and ready and not bits and (not known or goal or fault or far))
            if permit is None:
                continue
            with pytest.raises(RuntimeError):
                policy.complete(replace(permit), accepted=True)
            if opens:
                policy.map_opened(permit)
            with pytest.raises(RuntimeError):
                policy.map_opened(permit)
            policy.complete(permit, accepted=True)
            assert policy.anchored and policy.map_opens == int(opens)
            with pytest.raises(RuntimeError):
                policy.complete(permit, accepted=True)


def test_cannot_accept_unopened_map_but_can_cancel_it():
    policy = AnchorPolicy(uses_map=True)
    permit = policy.evaluate(0, safe_stop=True)
    assert permit is not None
    with pytest.raises(RuntimeError):
        policy.complete(permit, accepted=True)
    assert not policy.anchored and not policy.map_opens
    policy.complete(permit, accepted=False)
    assert policy.evaluate(0, safe_stop=True) is not None


@pytest.mark.parametrize('steady', [True, False])
def test_distance_debt_is_preserved_until_first_safe_stop(steady):
    for terrain, fraction in product(Passage, (.1, .25, .5)):
        p = AnchorPolicy(uses_map=True, anchored=True, steady_heading=steady)
        threshold = p.interval(terrain)
        assert p.evaluate(threshold * fraction, passage=terrain, safe_stop=False) is None
        assert p.evaluate(threshold, passage=terrain, safe_stop=True, suppressed=Suppression(1)) is None
        permit = p.evaluate(0, passage=terrain, safe_stop=True)
        assert permit and permit.reason is FixReason.LONG_DISTANCE


@pytest.fixture()
def grid():
    return build_nav_grid_from_weighted(_make_sample_grid(with_double_step=True), map_id='synthetic')


@pytest.mark.parametrize('confirmed,read,advance', list(product((False, True), (False, True), (5., 500.))))
def test_expiry_is_independent_of_polling(grid, confirmed, read, advance):
    clock = [30.]
    overlay = SessionObstacleOverlay(grid, lifetime_s=5, clock=lambda: clock[0])
    a = CellId(4, 3)
    assert a in overlay.report_contact(a, confirmed=confirmed).risk_seconds
    clock[0] += advance
    if read:
        assert a not in overlay.snapshot().risk_seconds
    assert a not in overlay.report_contact(a).blocked
    assert a in overlay.report_contact(a).blocked
    clock[0] += advance
    assert a in overlay.report_contact(a).risk_seconds


def test_replayed_contact_is_not_a_second_observation(grid):
    cell = CellId(3, 4)
    overlay = SessionObstacleOverlay(grid, clock=lambda: 0.)
    for _ in range(3):
        assert not overlay.report_contact(cell, evidence_id='attempt-a').blocked
    assert cell in overlay.report_contact(cell, evidence_id='attempt-b').blocked


def test_walk_through_clears_detours_and_contacts(grid):
    a = CellId(3, 3)
    for order in ('hit-first', 'avoid-first'):
        overlay = SessionObstacleOverlay(grid, clock=lambda: 0.)
        if order == 'hit-first':
            overlay.report_contact(a)
        overlay.avoid_temporarily(a)
        if order == 'avoid-first':
            overlay.report_contact(a)
        overlay.crossed((a,))
        assert not overlay.snapshot().risk_seconds
        assert not overlay.report_contact(a).blocked


def test_start_equals_goal_never_bypasses_validation(grid):
    search = TimeCostSearch(MotionProfile())
    view = SessionObstacleOverlay(grid).snapshot()
    a = CellId(1, 2)
    assert search.search(grid, view, RoutePolicy(), a, a) == ((), 0.)
    for cell, blocked, policy in (
        (CellId(-1, -1), view, RoutePolicy()), (a, replace(view, blocked=frozenset([a])), RoutePolicy()),
        (a, view, RoutePolicy(forbidden=frozenset([a]))), (replace(a, layer=1), view, RoutePolicy()),
    ):
        with pytest.raises(NavPlanError) as exc:
            search.search(grid, blocked, policy, cell, cell)
        assert exc.value.code == 'UnsupportedStart'


def test_nearest_uses_euclidean_distance_and_never_changes_known_layer(grid):
    for c in grid.cells:
        if c.layer == 0:
            assert grid.nearest_walkable(GridPoint(c.col, c.row), 1, max_radius=0) is None
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id='plain')
    point = GridPoint(3, 3)
    for a, b in ((CellId(6, 6), CellId(7, 3)), (CellId(6, 6), CellId(3, 7))):
        blocked = frozenset(grid.cells) - {a, b}
        assert grid.nearest_walkable(point, blocked=blocked, max_radius=4) == b
        assert grid.nearest_walkable(point, blocked=blocked, max_radius=3) is None


def _driver(tmp_path, grid, col, stamp, *, source='arrow', name='Alice', ambiguous=False, cache=None):
    bus = Mock(stopped=False, focus_lost=False)
    now = [2000]
    bus.now_ms.side_effect = lambda: now[0]

    def locate(*args, **kwargs):
        now[0] += 800
        x, y = grid.metadata.spec.cell_to_px(col, 5)
        return SimpleNamespace(x=x, y=y, z=None, source=source, yaw_deg=359., yaw_known=True,
                               discovered_name=name, ambiguous=ambiguous, confidence=.96, captured_ms=stamp)

    bus.locate_via_lease.side_effect = locate
    ctx = MapLocalizationContext(None, {}, tmp_path, 'test', 'Planet', self_name='Alice')
    loc = TwoStageMapLocalizer(bus, ctx)
    loc._pano_cache = cache if cache is not None else Mock()
    loc._h_rect = np.eye(3)
    bus.locate.side_effect = loc.locate
    return bus


@pytest.mark.parametrize('stamp', [1000, 1999, 3900])
def test_return_time_cannot_make_a_frame_fresh(tmp_path, grid, stamp):
    bus = _driver(tmp_path, grid, 2., stamp)
    policy = AnchorPolicy(uses_map=True)
    perm = policy.evaluate(0, safe_stop=True)
    assert perm
    with pytest.raises(NavPlanError):
        _trusted_fix(policy, bus, grid, perm, None)
    assert not policy.anchored and 1 <= policy.map_opens <= 2


@pytest.mark.parametrize("fault", ["age", "absent", "ambiguous", "name", "error", "focus", "stop"])
def test_rejected_observation_cannot_leave_visual_guidance(tmp_path, grid, fault):
    cache = Mock()
    bus = _driver(tmp_path, grid, 2., 1999 if fault == "age" else 2600,
                  name="Birch" if fault == "name" else "Alice", ambiguous=fault == "ambiguous", cache=cache)
    if fault == "absent":
        bus.locate_via_lease.side_effect = lambda *a, **k: None
    elif fault == "error":
        bus.locate_via_lease.side_effect = OSError("capture failed")
    bus.focus_lost = fault == "focus"
    bus.stopped = fault == "stop"
    if fault == "error":
        with pytest.raises(OSError):
            bus.locate(grid, FixReason.RECOVERY)
    else:
        assert bus.locate(grid, FixReason.RECOVERY) is None
    cache.discard_overview.assert_called()


@pytest.mark.parametrize("score,layer,error", [
    (.687, 0, .65), (.696, 0, .65), (.70, 0, .65), (.99, None, .25), (.93, 1, .66),
    (float("nan"), 0, .25), (.98, 0, float("inf")),
])
def test_weak_map_observations_leave_evidence_without_authorizing_motion(tmp_path, grid, score, layer, error):
    import json
    import math
    from maapetit.agent.navigation.nav_events import NavEventWriter

    bus = Mock(stopped=False, focus_lost=False)
    bus.now_ms.return_value = 1200
    candidate = PositionFix(GridPoint(2., 5.), layer, 0., 90., error, score, 1200)
    bus.locate.return_value = candidate
    policy = AnchorPolicy(uses_map=True)
    permit = policy.evaluate(0, safe_stop=True)
    assert permit
    with NavEventWriter("attempt", diagnostics_root=tmp_path, clock_ms=bus.now_ms) as writer:
        def observe():
            return _trusted_fix(policy, bus, grid, permit, None, writer, "heading", require_reliable=True)
        if candidate.reliable:
            assert observe() == candidate
        else:
            with pytest.raises(NavPlanError, match="AnchorUnavailable"):
                observe()
    rows = [json.loads(s) for s in (tmp_path / "attempt" / "events.jsonl").read_text("utf8").splitlines()]
    assert len(rows) == policy.map_opens == (1 if candidate.reliable else 2)
    assert policy.anchored == candidate.reliable
    for attempt, row in enumerate(rows):
        assert row["cause"] == ("weak_retry" if attempt else "heading")
        assert row["located"] and row["reliable"] == candidate.reliable
        assert row["score"] == (score if math.isfinite(score) else None)
        assert row["errorCells"] == (error if math.isfinite(error) else None)
        assert row["layer"] == layer
        assert row["yawDeg"] == 90.


@pytest.mark.parametrize('source,other,ambiguous', list(product(('name_only', 'arrow'), (False, True), (False, True))))
def test_identity_and_heading_have_independent_evidence(tmp_path, grid, source, other, ambiguous):
    bus = _driver(tmp_path, grid, 2., 2050, source=source,
                  name='Bob' if other else 'Alice', ambiguous=ambiguous)
    fix = bus.locate(grid, FixReason.START)
    if other or ambiguous:
        assert fix is None
    else:
        assert fix and fix.captured_ms == 2050
        assert (fix.body_yaw_deg is None) == (source == 'name_only')


@pytest.mark.parametrize('delta', [-.24, -.01, 0., .01, .24])
def test_a_position_straddling_a_step_does_not_confirm_either_layer(tmp_path, grid, delta):
    fix = _driver(tmp_path, grid, 5.5 + delta, 2140).locate(grid, FixReason.RECOVERY)
    assert fix is None or fix.layer is None
    for x, expected in ((5., 0), (6., 1), (7., 2), (8., 2)):
        assert _driver(tmp_path, grid, x, 2140).locate(grid, FixReason.RECOVERY).layer == expected


def test_file_order_and_observation_clock_are_independent_of_input_sequences(tmp_path):
    import json

    from maapetit.agent.navigation.nav_events import NavEventWriter

    clock = [0]
    with NavEventWriter('order', diagnostics_root=tmp_path, clock_ms=lambda: clock[0]) as writer:
        for seq, now in [(8, 95), (5, 110), (5, 110), (2, 200)]:
            clock[0] = now
            writer.write_state_change(seq, now, 'Start', 'Stop')
            writer.write_map_observation('RECOVERY', 5, located=False, heading=None, cause='landing')
    rows = [json.loads(s) for s in (tmp_path / 'order' / 'events.jsonl').read_text('utf8').splitlines()]
    assert [row['ordinal'] for row in rows] == list(range(1, 9))
    assert [row['monoMs'] for row in rows] == [95, 95, 110, 110, 110, 110, 200, 200]
    assert [row['seq'] for row in rows[::2]] == [8, 5, 5, 2]
    assert {row['cause'] for row in rows[1::2]} == {'landing'}


def test_capture_scope_never_re_labels_copies_or_another_session():
    from maapetit.agent.frame_clock import capture_window, captured_ms, remember_capture, snapshot

    image = np.zeros((1, 1, 3), np.uint8)
    with capture_window():
        remember_capture(image, 6)
        old = snapshot(image)
        remember_capture(image, 8)
        assert captured_ms(old) == 6 and captured_ms(image) == 8
        with capture_window():
            assert captured_ms(old) is None and captured_ms(image) is None
            remember_capture(image, 12)
            assert captured_ms(image) == 12
        assert captured_ms(image) == 8
    assert captured_ms(old) is None


@pytest.mark.parametrize('age,expires', [(44., False), (45., True), (90., True), (-.1, True)])
def test_ground_edge_contact_expires_but_missing_jump_prompt_stays_local(grid, age, expires):
    clock = [80.]
    overlay = SessionObstacleOverlay(grid, clock=lambda: clock[0])
    a = CellId(3, 4)
    edge = next(e for e in grid.edges_by_src[a] if e.kind is SegmentKind.AXIS)
    ledge = next(e for edges in grid.edges_by_src.values() for e in edges if e.kind is SegmentKind.SINGLE_STEP)
    overlay.block_step(edge)
    overlay.block_step(ledge)
    clock[0] += age
    pairs = overlay.snapshot().blocked_steps
    assert ((a, edge.dst) not in pairs) == expires
    assert (edge.dst, a) not in pairs and (ledge.src, ledge.dst) in pairs


@pytest.mark.parametrize('error', [.4, .6, .65])
def test_lateral_motion_inside_error_disks_does_not_trim_camera(grid, error):
    camera = Mock()
    guard = HeadingGuard(grid, camera, None)
    a = PositionFix(GridPoint(1, 3), 0, 0., 90., error, .85, 101)
    b = replace(a, point=GridPoint(4., 3.75), captured_ms=201)
    assert not guard.check(a, GridPoint(4., 3.), b, 0., blocked=frozenset())
    camera.align_north.assert_not_called()


@pytest.mark.parametrize('error', [.6, .65])
def test_occluded_motion_without_separated_positions_never_calibrates_camera(error):
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id='flat')
    camera = Mock()
    guard = HeadingGuard(grid, camera, None)
    a = PositionFix(GridPoint(6, 5), 0, 0., None, error, .9, 100)
    frames = iter([replace(a, captured_ms=200), replace(a, point=GridPoint(7.2, 5.), captured_ms=300)])
    with pytest.raises(NavPlanError, match='HeadingUnconfirmed'):
        guard.reference(a, lambda: next(frames), frozenset())
    camera.align_north.assert_not_called()


@pytest.mark.parametrize('boundary', [2, 3])
def test_turn_footprint_touching_forbidden_half_cell_is_not_safe(grid, boundary):
    cid = CellId(boundary, 3)
    cells = dict(grid.cells)
    cells[cid] = replace(cells[cid], surface=Surface.SUPPORTED_EDGE, step_seam=True)
    grid = replace(grid, cells=cells)
    fix = PositionFix(GridPoint(boundary, 3), 0, 0., 90., .2, .98, 120)
    assert not can_face(grid, fix, frozenset({CellId(boundary+1, 3)}))


def test_search_timing_is_local_and_never_counts_missing_phases_as_vision(tmp_path):
    import json
    from maapetit.agent.navigation.nav_events import NavEventWriter
    from maapetit.agent.navigation._scan_search import _SearchBudget
    from maapetit.agent.navigation.nav_evidence import MarkerEvidence, measure_search

    now = [0.]
    budget = _SearchBudget(lambda: now[0], 'shrink')
    now[0] = .1006
    budget.enter('sweep')
    now[0] = .2012
    budget.enter('verify')
    now[0] = .3021
    budget.record()
    assert sum(budget.elapsed.values()) == 302

    with measure_search() as passes:
        MarkerEvidence().save('no_marker', budget.elapsed)
        with measure_search() as nested:
            MarkerEvidence().save('miss', {'project': 765})
        MarkerEvidence().save('ok', {'project': 20})
    assert len(passes) == 2
    with NavEventWriter('timing', diagnostics_root=tmp_path, clock_ms=lambda: 1200) as w:
        for times, duration in [(passes, 409), (nested, 606), ([], 800)]:
            w.write_map_observation('RECOVERY', duration, located=False, heading=None, searches=times)
    rows = [json.loads(s) for s in (tmp_path / 'timing' / 'events.jsonl').read_text('utf8').splitlines()]
    for row in rows:
        assert 0 <= row['unattributedMs'] <= row['elapsedMs']
        assert sum(row['stageMs'].values()) + row['unattributedMs'] == row['elapsedMs']
    assert rows[0]['unattributedMs'] == 87
    assert rows[0]['searchResults'] == ['no_marker', 'ok']
    assert rows[1]['timingInvalid'] and rows[1]['unattributedMs'] == 606
    assert rows[2]['stageMs'] == {}


@pytest.mark.parametrize("diagonal", [False, True])
@pytest.mark.parametrize("sx,sy", list(product((-1, 1), repeat=2)))
@pytest.mark.parametrize("travel", [.18, 2.4])
def test_unknown_direction_respects_forbidden_cell_extent_and_subcell_origin(travel, sx, sy, diagonal):
    from maapetit.agent.navigation.start_clearance import footprint

    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    cy = 5 if sy > 0 else 6  # Mirror around the middle of a 12-row map.
    p = GridPoint(7 + .38*sx, cy + .38*sy)
    fix = PositionFix(p, 0, 0., None, .25, .9, 100)
    cells = set(footprint(grid, fix, travel))
    assert can_face(grid, fix, frozenset())
    # Check a short turn and the historical four-cell counterexample.
    near, far = (1, int(diagonal)), (2, int(diagonal))
    if travel == 2.4:
        near, far = ((3, 3), (4, 4)) if diagonal else ((5, 0), (6, 0))
    for (dx, dy), safe in ((near, False), (far, True)):
        cell = CellId(7 + dx*sx, cy + dy*sy)
        assert (cell not in cells) == safe
        if travel == .18:
            assert can_face(grid, fix, frozenset({cell})) == safe


@pytest.mark.parametrize("dx,dy", [(3, 3), (-3, 3), (-3, -3), (3, -3)])
def test_no_arrow_never_probes_towards_a_forbidden_diagonal(dx, dy):
    camera = Mock()
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    guard = HeadingGuard(grid, camera, None)
    a = PositionFix(GridPoint(7, 5), 0, 0., None, .25, .9, 100)
    frames = iter([replace(a, captured_ms=200), replace(a, point=GridPoint(9, 5), captured_ms=300)])
    with pytest.raises(NavPlanError, match="HeadingUnconfirmed"):
        guard.reference(a, lambda: next(frames), frozenset({CellId(7+dx, 5+dy)}))
    camera.face_forward.assert_not_called()
    camera.align_north.assert_not_called()


@pytest.mark.parametrize("contact", [False, True])
@pytest.mark.parametrize("bad", [None, float("nan"), float("inf")])
def test_missing_reference_is_not_permission_to_press_a_key(contact, bad):
    camera = Mock()
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    guard = HeadingGuard(grid, camera, None)
    fix = PositionFix(GridPoint(7, 5), 0, 0., bad, .25, .9, 100)
    fresh = Mock(return_value=replace(fix, captured_ms=200))
    with pytest.raises(NavPlanError, match="HeadingUnconfirmed"):
        guard.reference(fix, fresh, frozenset(), verify_contact=contact)
    assert fresh.call_count <= 1
    assert not camera.mock_calls


@pytest.mark.parametrize("y", [4.62, 6.38])
def test_footprint_includes_border_reached_only_by_position_uncertainty(y):
    from maapetit.agent.navigation.start_clearance import footprint

    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    fix = PositionFix(GridPoint(7., y), 0, 0., None, .25, .9, 100)
    border = CellId(7, 0 if y < 5 else 11)
    assert border not in footprint(grid, replace(fix, error_cells=.1), 2.4)
    assert border in footprint(grid, fix, 2.4)


@pytest.mark.parametrize("dx,dy,arrow", [(3, 1.2, 112.), (2, 2., 135.)])
@pytest.mark.parametrize("issue", ["clear", "weak_origin", "weak_end", "touch", "occupied", "forbidden"])
def test_north_trim_requires_reliable_endpoints_and_a_clear_swept_path(dx, dy, arrow, issue):
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    camera = Mock()
    a = PositionFix(GridPoint(7, 5), 0, 0., 90., .25, .9, 100)
    b = replace(a, point=GridPoint(7+dx, 5+dy), body_yaw_deg=arrow, captured_ms=200)
    if issue == "weak_origin":
        a = replace(a, score=.65)
    if issue == "weak_end":
        b = replace(b, score=.65)
    if issue in ("occupied", "touch"):
        # The diagonal only touches (8, 5) at a corner, the shallower
        # segment clips (8, 6) between regular half-cell samples.
        obstacle = CellId(8, 5 if issue == "touch" else 6)
        cells = dict(grid.cells)
        cells[obstacle] = replace(cells[obstacle], surface=Surface.BLOCKED)
        grid = replace(grid, cells=cells)
    guard = HeadingGuard(grid, camera, None)
    if issue == "clear":
        assert guard.check(a, GridPoint(10., 5.), b, 0., blocked=frozenset())
        camera.align_north.assert_called_once()
    else:
        blocked = frozenset({CellId(8, 6)}) if issue == "forbidden" else frozenset()
        with pytest.raises(NavPlanError, match="Heading"):
            guard.check(a, GridPoint(10., 5.), b, 0., blocked=blocked)
        camera.align_north.assert_not_called()


def test_turn_tangency_agrees_with_integer_hundredths_on_both_sides():
    from maapetit.agent.navigation.start_clearance import footprint

    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    for center, (reach, travel), error, offset in product(
        (8, 169), ((30, .18), (400, 2.4)), (10, 25, 60, 65), range(-50, 51, 5),
    ):
        x, y = center*100+50, center*100+offset
        fix = PositionFix(GridPoint(x/100, y/100), 0, 0., None, error/100, .95, 100)
        expected = {
            CellId(i, j)
            for i in range(center-6, center+7) for j in range(center-6, center+7)
            if max(0, abs(100*i-x)-50)**2 + max(0, abs(100*j-y)-50)**2 <= (reach+error)**2
        }
        assert set(footprint(grid, fix, travel)) == expected


@pytest.mark.parametrize("dx,dy", [(337, 147), (319, 147), (218, -53)])
def test_trace_includes_both_sides_of_an_exact_corner_in_either_direction(dx, dy):
    grid = build_nav_grid_from_weighted(_make_sample_grid(), map_id="plain")
    guard = HeadingGuard(grid, Mock(), None)
    for sign in (1, -1):
        a = PositionFix(GridPoint((750+sign*dx)/100, (750+sign*dy)/100), 0, 0., None, .25, .95, 100)
        b = replace(a, point=GridPoint((750-sign*dx)/100, (750-sign*dy)/100))
        assert guard._clear_trace(a, b, frozenset())
        for x, y in product((7, 8), repeat=2):
            assert not guard._clear_trace(a, b, frozenset({CellId(x, y)}))
