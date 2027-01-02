"""Cross-floor invariants use measured elevation, not island IDs or a fixed layer range."""
from dataclasses import replace
from itertools import product

import numpy as np
import pytest

from maapetit.agent.navigation import v2_contracts as nav
from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid
from maapetit.agent.next.l2.nav_localizer import _floor_at
from maapetit.agent.navigation.start_clearance import can_face


def _grid(profile, *, vertical=False, links=()):
    z = np.tile(np.array(profile, np.float32), (7, 1))
    if vertical:
        z = z.T.copy()
    cost = np.ones_like(z)
    dry = np.full(z.shape, nav.TERRAIN_FLAT, np.uint8)
    raw = WeightedTraversableGrid(cost, np.zeros_like(dry), dry,
                                  terrain=HeightTerrain(z, .6, JumpTable.from_rows(links)))
    return nav.build_nav_grid_from_weighted(raw, map_id="synthetic")


def _fix(grid, x, y):
    point = nav.GridPoint(x, y)
    layer, h = _floor_at(grid, point, .25)
    return nav.PositionFix(point, layer, h, 90., .25, .91, 100)


@pytest.mark.parametrize("vertical,reverse,level", list(product([False, True], [False, True], [-2, 0, 7])))
def test_preview_warns_on_cliff_starts_but_preserves_reciprocal_stairs(vertical, reverse, level):
    from maapetit.agent.navigation.start_clearance import preview_can_face

    for slope, permitted in (([0., 0., 0., .6, .6, .6], False), ([0., 0., .16, .44, .6, .6], True)):
        z = np.array(slope) + .6*level
        grid = _grid(z[::-1] if reverse else z, vertical=vertical)
        for i in (1, 2, 3, 4):
            x, y = (3, i) if vertical else (i, 3)
            origin = grid.find_cell_at(x, y).id
            peer = grid.find_cell_at(x + int(vertical), y + int(not vertical)).id
            fix = _fix(grid, x, y)
            assert preview_can_face(grid, origin, frozenset()) == (permitted or i in (1, 4))
            for blocked in (frozenset(), frozenset({peer})):
                assert preview_can_face(grid, origin, blocked) == can_face(grid, fix, blocked)
                assert not preview_can_face(grid, origin, frozenset({origin}))


@pytest.mark.parametrize("vertical,reverse,level", list(product([False, True], [False, True], [-3, 0, 6, 12])))
def test_a_short_turn_can_touch_a_reciprocal_stair_but_cannot_confirm_a_floor_across_it(vertical, reverse, level):
    z = np.array([0., 0., .16, .44, .60, .60]) + level * .6
    grid = _grid(z[::-1] if reverse else z, vertical=vertical)
    for start, end in ((2, 3), (3, 2)):
        fix = _fix(grid, 3, start) if vertical else _fix(grid, start, 3)
        assert fix.reliable
        assert fix.layer == level + int((start == 3) != reverse)
        assert _floor_at(grid, fix.point, .50) == (None, None)
        assert can_face(grid, fix, frozenset())
        assert not can_face(grid, replace(fix, error_cells=.6), frozenset())
        assert not can_face(grid, replace(fix, score=.65), frozenset())
        assert not can_face(grid, replace(fix, elevation_m=None), frozenset())
        assert not can_face(grid, replace(fix, elevation_m=fix.elevation_m + .6), frozenset())
        peer = grid.find_cell_at(3, end) if vertical else grid.find_cell_at(end, 3)
        assert peer and not can_face(grid, fix, frozenset({peer.id}))
        origin = grid.metadata.spec.clamp_cell(fix.point.col, fix.point.row, fix.layer)
        for pair in ((origin, peer.id), (peer.id, origin)):
            assert not can_face(grid, fix, frozenset(), blocked_steps=frozenset({pair}))


@pytest.mark.parametrize("fault", ["one_way", "jump", "blocked", "water", "seam", "unknown", "second_lip"])
def test_cross_floor_turn_requires_the_whole_disc_and_both_directions(fault):
    grid = _grid([0., 0., .16, .44, .60, .60])
    fix = _fix(grid, 2, 3)
    start, end = nav.CellId(2, 3, 0), nav.CellId(3, 3, 1)
    cells, edges = dict(grid.cells), dict(grid.edges_by_src)
    if fault == "one_way":
        edges[end] = ()
    elif fault == "jump":
        edges[start] = (nav.NavEdge(start, end, .6, nav.SegmentKind.SINGLE_STEP),)
    elif fault == "second_lip":
        del cells[nav.CellId(2, 2, 0)]
    else:
        attr = {"blocked": {"surface": nav.Surface.BLOCKED}, "water": {"region": nav.Region.WATER},
                "seam": {"step_seam": True}, "unknown": {"elevation_m": None}}
        cells[end] = replace(cells[end], **attr[fault])
    assert not can_face(replace(grid, cells=cells, edges_by_src=edges), fix, frozenset())


@pytest.mark.parametrize("floor", [-50000, -32768, 0, 32767, 50000])
def test_layer_index_never_wraps_an_imported_height(floor):
    grid = _grid([floor * .6] * 5)
    assert grid.layers == (floor,)
    assert grid.get(nav.CellId(2, 3, floor))
    assert not grid.get(nav.CellId(2, 3, floor + 65536))


@pytest.mark.parametrize("vertical", [False, True])
def test_indexed_queries_agree_with_materialized_edges_at_any_floor(vertical):
    grid = _grid(np.array([0., 0., .16, .44, .60, .60]) + 7 * .6, vertical=vertical)
    plain = replace(grid, cells=dict(grid.cells), edges_by_src=dict(grid.edges_by_src))
    for x, y in product(range(-1, 8), repeat=2):
        for layer in (None, -1, 0, 7, 8, 9):
            assert grid.find_cell_at(x, y, layer) == plain.find_cell_at(x, y, layer)
    for a in plain.cells:
        for b in plain.cells:
            expected = any(e.dst == b and e.kind == nav.SegmentKind.STAIR for e in plain.edges_by_src[a])
            assert grid.has_stair(a, b) == plain.has_stair(a, b) == expected


@pytest.mark.parametrize("floor", [-2, 0, 7])
def test_same_layer_number_cannot_hide_an_unwalkable_height_change(floor):
    # Both cells round to the same layer, but the in-between lip exceeds the walking limit.
    grid = _grid(np.array([-.26, -.26, -.26, .26, .26]) + floor*.6)
    fix = _fix(grid, 2, 3)
    assert fix.layer == floor and not can_face(grid, fix, frozenset())


@pytest.mark.parametrize("reverse,vertical", list(product([False, True], repeat=2)))
def test_extended_grade_needs_continuous_treads_and_parallel_support(reverse, vertical):
    profile = np.array([0., 0., .1, .2, .3, .4, .5, .6, .6])
    for z, expected in [(profile, True), (np.array([0, 0, .2, .2, .2, .4, .4, .4, .6]), False)]:
        grid = _grid(z[::-1] if reverse else z, vertical=vertical)
        line = [grid.find_cell_at(3, i) if vertical else grid.find_cell_at(i, 3) for i in range(len(z))]
        for direction in (line, line[::-1]):
            transitions = [(a.id, b.id) for a, b in zip(direction, direction[1:]) if a.id.layer != b.id.layer]
            assert len(transitions) == 1
            a, b = transitions[0]
            assert any(e.dst == b and e.kind == nav.SegmentKind.STAIR for e in grid.edges_by_src[a]) == expected


@pytest.mark.parametrize("level", [-2, 0, 7])
def test_parallel_banks_without_a_full_rise_are_not_stairs(level):
    profile = np.array([-.50, -.43, -.335, -.235, -.14, -.07, -.056, -.042]) + level * .6
    for z in (profile, profile[::-1]):
        grid = _grid(z)
        for node in grid.cells.values():
            assert all(e.kind != nav.SegmentKind.STAIR for e in grid.edges_by_src[node.id])


def test_a_single_strip_of_small_gradients_is_not_a_staircase():
    from maapetit.agent.navigation.terrain_transitions import TerrainTransitions

    heights = np.tile(np.linspace(0., .6, 7, dtype=np.float32), (3, 1))
    dry = np.ones(heights.shape, bool)
    dry[::2, :] = False
    assert not TerrainTransitions(heights, dry).stair(2, 1, 1, 0)
    dry[:] = True
    assert TerrainTransitions(heights, dry).stair(2, 1, 1, 0)
    heights[:, 1] = np.nan
    assert not TerrainTransitions(heights, dry).stair(2, 1, 1, 0)


@pytest.mark.parametrize("down", [False, True])
@pytest.mark.parametrize("fault", ["ok", "reversed", "gap", "unknown", "nan", "negative"])
def test_a_jump_needs_consistent_direction_cost_and_geometry(down, fault):
    u, v = (17, 16) if down else (16, 17)
    fee = {"nan": float("nan"), "negative": -1.}.get(fault, .2)
    kind = {"reversed": int(not down), "gap": 2, "unknown": 90}.get(fault, int(down))
    grid = _grid([0., 0., .6, .6, .6], links=[(u, v, fee, kind)])
    a = grid.find_cell_at(u % 5, 3).id
    b = grid.find_cell_at(v % 5, 3).id
    assert any(e.dst == b for e in grid.edges_by_src[a]) == (fault == "ok")
    assert not any(e.dst == a for e in grid.edges_by_src[b])
    if fault != "ok":
        assert not grid.may_reach(a, b)
