"""Directed reachability is a one-sided rejection test. The oracle enumerates actual edges."""
from dataclasses import replace
from itertools import product

import numpy as np
import pytest

from maapetit.agent.navigation import v2_contracts as nav, weighted_grid as wg
from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.next.l3.nav_twin import MotionProfile
from maapetit.agent.next.l4.nav_planner import SessionObstacleOverlay, TimeCostSearch, patrol_reachability


def _terrain(z, *, jumps=False, codes=None):
    h, w = z.shape
    active = ~np.isposinf(z)
    z = np.where(active, z, 0).astype(np.float32)
    if codes is None:
        codes = np.full(z.shape, nav.TERRAIN_FLAT, np.uint8)
    links = {}
    if jumps:
        for i in range(h * w):
            y, x = divmod(i, w)
            links[i] = tuple(
                (a * w + b, .2, 1) for a, b in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1), (y + 1, x + 1))
                if 0 <= a < h and 0 <= b < w
            )
    table = JumpTable(links, frozenset((i, t) for i in links for t, _, _ in links[i]), {})
    return wg.WeightedTraversableGrid(np.where(active, 1., np.inf).astype('float32'),
                                     np.zeros_like(z, 'uint8'), codes, terrain=HeightTerrain(z, .6, table))


def _grids():
    for shape, extra in (((2, 2), np.nan), ((1, 4), 1.2)):
        for vals in product([np.inf, 0., .3, .6, extra], repeat=4):
            yield _terrain(np.array(vals).reshape(shape), jumps=True)
    rng = np.random.default_rng(8181)
    for _ in range(250):
        shape = tuple(rng.integers(3, 9, size=2))
        z = rng.choice([0., .3, .33, .545, .6, .655, .93, 1.2, 1.53, -.3, -.6, np.nan, np.inf], size=shape)
        codes = rng.choice([nav.TERRAIN_FLAT] * 7 + [nav.TERRAIN_WATER_DEEP, nav.TERRAIN_RIVER_NARROW,
                                                   nav.TERRAIN_BRIDGE], size=shape)
        yield _terrain(z, jumps=True, codes=codes)


def test_component_filter_must_cover_every_reachable_pair():
    for terrain in _grids():
        grid = nav.build_nav_grid_from_weighted(terrain, map_id='property')
        keys = tuple(grid.cells)
        assert len(grid.cells) == len(grid.edges_by_src) == np.isfinite(terrain.cost).sum()
        assert keys == tuple(grid.edges_by_src)
        for start in reversed(keys):
            stack, reached = [start], {start}
            while stack:
                for edge in grid.edges_by_src[stack.pop()]:
                    if edge.dst not in reached:
                        stack.append(edge.dst)
                        reached.add(edge.dst)
            for goal in reached:
                assert grid.may_reach(start, goal), (start, goal, terrain.terrain.height)
        assert tuple(dict(grid.cells)) == keys
        assert tuple(dict(grid.edges_by_src)) == keys


def test_a_snapshot_is_read_only_and_detached_from_the_source():
    terrain = _terrain(np.array([[0., .16, .44, .60], [0., .16, .44, .60]]))
    first = nav.build_nav_grid_from_weighted(terrain, map_id='a')
    other = nav.build_nav_grid_from_weighted(terrain, map_id='a')
    keys = tuple(first.cells)
    expected = (dict(first.cells), dict(first.edges_by_src))
    terrain.terrain.height.fill(9.)
    terrain.cost.fill(np.inf)
    terrain.terrain_code.fill(nav.TERRAIN_WATER_DEEP)
    for view in (other.cells, other.edges_by_src):
        assert not hasattr(type(view), "__setitem__")
        assert not hasattr(type(view), "__delitem__")
    assert (dict(other.cells), dict(other.edges_by_src)) == expected


@pytest.mark.parametrize('reverse,axis,outer', list(product((False, True), (0, 1), (0, 3))))
def test_detouring_around_a_cell_cannot_destroy_stair_evidence(reverse, axis, outer):
    z = np.array([[0., .16, .44, .60]])
    if reverse:
        z = z[:, ::-1]
    grid = nav.build_nav_grid_from_weighted(_terrain(z if axis else z.T), map_id='stairs')
    cells = tuple(grid.cells)
    avoid = frozenset([cells[outer]])
    view = replace(SessionObstacleOverlay(grid).snapshot(), blocked=avoid)
    for a, b in ((1, 2), (2, 1)):
        edges, _ = TimeCostSearch(MotionProfile()).search(grid, view, nav.RoutePolicy(), cells[a], cells[b])
        assert len(edges) == 1 and edges[0].kind is nav.SegmentKind.STAIR


def test_directed_links_and_custom_topologies_keep_their_own_authority():
    grid = nav.build_nav_grid_from_weighted(_terrain(np.array([[0., np.inf, 0.]])), map_id='split')
    a, b = grid.cells
    assert not grid.may_reach(a, b)
    edge = nav.NavEdge(a, b, 1.2, nav.SegmentKind.SINGLE_STEP)
    given = {a: (edge,), b: ()}
    changed = replace(grid, edges_by_src=given)
    given.clear()
    assert changed.may_reach(a, b)
    assert changed.edges_by_src[a] == (edge,)


@pytest.mark.parametrize("dx,dy", [(1, 0), (0, 1), (-1, 0), (0, -1)])
@pytest.mark.parametrize("rise", [-1, 1])
def test_diagonal_to_lip_cannot_erase_the_supported_approach(dx, dy, rise):
    """The cheapest arrival can cross the lip but the executor cannot jump from it."""
    start = nav.CellId(4 - dx + dy, 4 - dy - dx)
    dry = nav.CellId(4 - dx, 4 - dy)
    lip = nav.CellId(4, 4)
    goal = nav.CellId(4 + dx, 4 + dy, rise)
    cells = {c: nav.NavCell(c, nav.Surface.CLEAR, nav.Region.LAND) for c in (start, dry, lip, goal)}
    cells[lip] = replace(cells[lip], step_seam=True, passage=nav.Passage.SEAM)
    diagonal = nav.NavEdge(start, lip, .6 * 2**.5, nav.SegmentKind.DIAGONAL45)
    walk = nav.NavEdge(start, dry, .6, nav.SegmentKind.AXIS)
    approach = nav.NavEdge(dry, lip, .6, nav.SegmentKind.AXIS)
    jump = nav.NavEdge(lip, goal, .6, nav.SegmentKind.SINGLE_STEP)
    grid = nav.NavGridSnapshot(
        nav.MapMetadata("cliff", "1", nav.GridSpec(9, 9)), cells,
        {start: (diagonal, walk), dry: (approach,), lip: (jump,), goal: ()}, (0, rise),
    )
    overlay = SessionObstacleOverlay(grid)
    view, policy = overlay.snapshot(), nav.RoutePolicy()
    search = TimeCostSearch(MotionProfile())
    assert search.search(grid, view, policy, start, lip)[0] == (diagonal,)
    assert search.search(grid, view, policy, lip, goal)[0] == (jump,)
    assert search.search(grid, view, policy, start, goal)[0] == (walk, approach, jump)
    assert goal in patrol_reachability(grid, view, policy, start)[0]
    # Disable only the last dry approach. Keep the diagonal and jump individually legal.
    no_approach = replace(grid, edges_by_src={**grid.edges_by_src, dry: ()})
    # A bridge cannot supply a dry approach even if it is traversable.
    bridge = replace(grid, cells={**cells, dry: replace(cells[dry], passage=nav.Passage.BRIDGE)})
    for graph in (no_approach, bridge):
        assert goal not in patrol_reachability(graph, view, policy, start)[0]
        with pytest.raises(nav.NavPlanError, match="No path"):
            search.search(graph, view, policy, start, goal)


@pytest.mark.parametrize("turn", [False, True])
def test_unverified_landing_can_only_continue_one_more_step_in_line(turn):
    a, b = nav.CellId(1, 1), nav.CellId(2, 1, 1)
    c = nav.CellId(2, 2, 2) if turn else nav.CellId(3, 1, 2)
    d = nav.CellId(c.col + 1, c.row, 3)
    cells = {p: nav.NavCell(p, nav.Surface.CLEAR, nav.Region.LAND, step_seam=p in (b, c))
             for p in (a, b, c, d)}
    edges = {x: (nav.NavEdge(x, y, .6, nav.SegmentKind.SINGLE_STEP),)
             for x, y in ((a, b), (b, c), (c, d))}
    grid = nav.NavGridSnapshot(nav.MapMetadata("steps", "1", nav.GridSpec(6, 6)), cells, edges, (0, 1, 2, 3))
    policy, view = nav.RoutePolicy(), SessionObstacleOverlay(grid).snapshot()
    reached, _ = patrol_reachability(grid, view, policy, a)
    assert (c in reached) == (not turn)
    assert d not in reached
    search = TimeCostSearch(MotionProfile())
    if not turn:
        assert len(search.search(grid, view, policy, a, c)[0]) == 2
    with pytest.raises(nav.NavPlanError):
        search.search(grid, view, policy, a, c if turn else d)


@pytest.mark.parametrize('n,limit', [(2, 0), (8, 1), (101, 20000)])
def test_reach_budget_exhaustion_falls_back_to_exact_weighted_search(monkeypatch, n, limit):
    monkeypatch.setattr(wg, '_REACH_MAX_COND_EDGES', limit)
    y, x = np.indices((n, n))
    z = (((x % 2) + 2 * (y % 2)) * .6).astype('float32')
    ones = np.ones_like(z)
    grid = wg.WeightedTraversableGrid(ones, ones * 0, ones * 0, terrain=HeightTerrain(z, .6))
    a, b = grid.cell_to_world(1, 0), grid.cell_to_world(0, 0)
    for _ in range(2):
        assert wg.weighted_astar_plan(grid, a, b, simplify=False).reachable
        assert not wg.weighted_astar_plan(grid, b, a, simplify=False).reachable


@pytest.mark.parametrize('scale', [1., 7., 16., 24.5])
def test_canvas_edges_agree_with_cell_selection(scale):
    spec = nav.GridSpec(9, 9, resolution_px=scale)
    for x, y, offset in product(range(1, 9), range(1, 9), (0, .0001, -.0001)):
        p = spec.px_to_cell((x + offset) * scale, (y + offset) * scale)
        assert spec.clamp_cell(p.col, p.row) == nav.CellId(x - (offset < 0), y - (offset < 0))


def test_route_worker_uses_the_same_motion_model_without_loading_unrelated_workflows():
    import subprocess
    import sys

    program = """
import sys
from maapetit.agent.next.l4 import island_route, nav_planner
assert not any('next.l3.cooking' in k or 'next.l2.cooking' in k for k in sys.modules)
from maapetit.agent.next.l3 import nav_twin, CookingMacros, BagMacros
assert island_route.MotionProfile is nav_twin.MotionProfile
assert nav_planner.MotionModel is nav_twin.MotionModel
"""
    subprocess.run([sys.executable, '-B', '-c', program], check=True)


@pytest.mark.parametrize('shape', [(1, 1), (1, 7), (7, 1), (2, 3), (5, 5), (11, 13)])
def test_neighborhood_evidence_respects_borders_unknown_heights_and_subcell_steps(shape):
    # The oracle enumerates actual grid cells. Padding is blocked but never a water source
    # or a zero-height measurement. Unwalkable neighbors can still be high ground.
    from maapetit.agent.navigation._grid_topology import terrain_neighborhood
    from maapetit.agent.navigation.jump_edges import WALK_STEP_TOL

    rng = np.random.default_rng(713)
    # The raster compares float32 values. A scalar against a Python float promotes to float64 in NumPy 1.x.
    cutoff = np.float32(WALK_STEP_TOL)
    levels = np.array([np.nan, np.inf, -np.inf, 0., .6, -.6, cutoff,
                       np.nextafter(cutoff, np.float32(0)), np.nextafter(cutoff, np.float32(1))], np.float32)
    for i in range(28):
        water = rng.random(shape) < .08
        walk = rng.random(shape) > .05
        clear = walk & (rng.random(shape) > .02)
        heights = rng.choice(levels, shape)
        if i < 5:
            walk.fill(True)
            clear.fill(True)
            water.fill(False)
            heights.fill([np.nan, -1., 1., np.inf, -np.inf][i])
        if i % 3 == 0:
            water, clear, walk, heights = (a[::-1, ::-1] for a in (water, clear, walk, heights))
        z = None if i == 5 else heights
        results = terrain_neighborhood(walk, clear, water, z)
        assert all(m.dtype == np.bool_ and m.shape == shape for m in results)
        for y, x in np.ndindex(*shape):
            def region(a, r):
                return a[max(0, y-r):y+r+1, max(0, x-r):x+r+1]
            close = region(walk, 1)
            wide = region(clear, 2)
            values = region(heights, 2)
            finite = values[np.isfinite(values)]
            expected = (region(water, 1).any(), wide.size == 25 and wide.all(),
                        close.size < 9 or not close.all(),
                        z is not None and finite.size > 0 and finite.max()-finite.min() > cutoff)
            assert tuple(m[y, x] for m in results) == expected, (shape, i, x, y)


@pytest.mark.parametrize('shape', [(0, 0), (0, 3), (4, 0)])
def test_empty_raster_provides_no_implicit_start_or_route(shape):
    snapshot = nav.build_nav_grid_from_weighted(_terrain(np.zeros(shape)), map_id="empty")
    assert not snapshot.cells and not snapshot.edges_by_src
    assert not snapshot.has_walkable(nav.CellId(0, 0))
