"""Regressions for maximum-zoom capture and physically supported map transitions."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from maapetit.agent.navigation.jump_edges import JumpTable
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings
from maapetit.agent.navigation.scan_registration import TreeReviewRequired, check_tree_changes
from maapetit.agent.navigation.tree_canopy import _repeat_crown
from maapetit.agent.navigation.v2_contracts import CellId, RoutePolicy, SegmentKind, build_nav_grid_from_weighted
from maapetit.agent.next.l3.nav_twin import MotionProfile
from maapetit.agent.next.l4.nav_planner import RecoveryPolicy, SessionObstacleOverlay, TimeCostSearch
from tests.test_next_nav_v2_core import _make_sample_grid


def test_dense_profile_roundtrips_with_real_device_steps(tmp_path):
    history = ScanHistory(tmp_path / "islands")
    settings = ScanSettings.parse({"preset": "dense"})
    history.save(settings)
    screen = history.catalog([1600, 900])
    assert screen["settings"]["preset"] == "dense"
    assert screen["preview"]["native_step"] == [425, 200]
    assert screen["preview"]["gesture"] == [340, 160]
    assert screen["preview"]["settle"] == 350
    assert history.catalog([1280, 720])["preview"]["gesture"] == [306, 144]
    assert history.catalog([3840, 2160])["preview"]["settle"] == 420
    assert history.catalog([1920, 1200])["preview"]["gesture"] == [340, 144]
    runtime = SimpleNamespace(controller=SimpleNamespace(resolution=(2560, 1080)),
                              viewport=SimpleNamespace(frame_size=(1706, 720), vertical_scale=1.))
    measured = settings.capture_plan(runtime, .75)
    assert measured["gesture"] == [256, 160]
    assert measured["native_step"] == [512, 240]
    assert measured["step"] == [341, 160]
    assert settings.capture_plan(None, 1.)["native_step"] is None
    manual = ScanSettings.parse(dict(preset="custom", horizontal=401, vertical=201, settle=310))
    assert manual.geometry((1280, 720), None, 1., 1.)["gesture"] == [400, 200]
    assert replace(settings, adaptive=False).geometry((1280, 720), None, 1., 1.)["gesture"] == [340, 160]
    with pytest.raises(ValueError, match="InvalidScan"):
        ScanSettings.parse({"adaptive": "false"})


def test_descending_a_cliff_requires_a_real_link_or_a_graded_stair():
    terrain = _make_sample_grid()
    assert terrain.terrain
    terrain.terrain.height[:6, :] = .60
    terrain.terrain.height[5:7, 5:8] = np.array([[.48], [.27]])
    terrain.terrain.height[7, 5:8] = .09
    terrain.terrain.height[5, 12] = np.nan
    grid = build_nav_grid_from_weighted(terrain, map_id="stairs")
    down = [e for edges in grid.edges_by_src.values() for e in edges if e.src.layer > e.dst.layer]
    assert len(down) == 3
    assert {e.kind for e in down} == {SegmentKind.STAIR}
    assert all(e.dst.col == e.src.col and e.src.row == 5 for e in down)
    assert min(down, key=lambda e: e.extra_cost_s).src.col == 6
    assert not grid.edges_by_src.get(CellId(12, 5, 0))
    assert not any(e.dst.row > 5 for e in grid.edges_by_src[CellId(4, 5, 1)])
    assert not any(e.dst.row < 6 for e in grid.edges_by_src[CellId(4, 6, 0)])


def test_route_preference_uses_only_valid_directional_links_and_keeps_stairs_as_fallback():
    terrain = _make_sample_grid()
    assert terrain.terrain
    terrain.terrain.height[:6, :] = .60
    terrain.terrain.height[5:8, 5:8] = np.array([[.48], [.27], [.09]])
    takeoff, landing = CellId(9, 6, 0), CellId(9, 5, 1)
    u, v = 6 * 16 + 9, 5 * 16 + 9
    table = JumpTable({u: ((v, 1., 0),)}, frozenset({(u, v)}), {"up": 1})
    grid = build_nav_grid_from_weighted(replace(terrain, terrain=replace(terrain.terrain, jumps=table)), map_id="choice")
    overlay = SessionObstacleOverlay(grid).snapshot()
    search = TimeCostSearch(MotionProfile())
    low, high = CellId(9, 9, 0), CellId(9, 2, 1)
    options = RoutePolicy(prefer_stairs=False)

    def crossings(policy, start=low, goal=high):
        path, _ = search.search(grid, overlay, policy, start, goal)
        return [edge.kind for edge in path if edge.src.layer != edge.dst.layer]

    assert crossings(RoutePolicy()) == [SegmentKind.STAIR]
    assert crossings(options) == [SegmentKind.SINGLE_STEP]
    assert crossings(options, high, low) == [SegmentKind.STAIR]
    assert crossings(options, low, CellId(6, 9, 0)) == []
    for closed in (takeoff, landing):
        assert crossings(replace(options, forbidden=frozenset({closed}))) == [SegmentKind.STAIR]
    assert crossings(replace(options, risk_seconds={landing: 20.})) == [SegmentKind.STAIR]


def test_unsupported_jump_is_not_an_exit():
    terrain = _make_sample_grid(with_double_step=True)
    assert terrain.terrain
    terrain.cost[5, 8] = np.inf
    grid = build_nav_grid_from_weighted(terrain, map_id="landing")
    assert not any(e.dst == CellId(7, 5, 2) for e in grid.edges_by_src[CellId(6, 5, 1)])


def test_verified_retreat_is_adjacent_and_cannot_enter_blocked_edges():
    terrain = _make_sample_grid()
    terrain.cost[6, 7] = np.inf
    grid = build_nav_grid_from_weighted(terrain, map_id="corner")
    current, north, east = CellId(6, 5, 0), CellId(6, 4, 0), CellId(7, 5, 0)
    overlay = SessionObstacleOverlay(grid)
    exits = RecoveryPolicy.retreat_options(grid, current, east, north, overlay.snapshot(), frozenset())
    assert exits[-1] == north and east not in exits
    edge = next(e for e in grid.edges_by_src[current] if e.dst == north)
    view = overlay.block_step(edge)
    assert (north, current) not in view.blocked_steps
    exits = RecoveryPolicy.retreat_options(grid, current, east, north, view, frozenset({CellId(5, 5, 0)}))
    assert north not in exits and CellId(5, 5, 0) not in exits


def test_previous_crown_is_evidence_only_if_visible_in_new_image():
    image = np.full((120, 120, 3), (48, 104, 52), np.uint8)
    image[46:60, 48:72] = (65, 215, 65)
    image[60:74, 48:72] = (35, 80, 35)
    tree = TreeObject("old", 60, 60, 50, 50, "plain", False, .9, 0., (48, 46, 24, 28))
    shifted = np.roll(image, 5, axis=1)
    verified = _repeat_crown(tree, image, shifted, 10)
    assert verified and verified.x == 65 and verified.detector == "registered_crown"
    assert _repeat_crown(tree, image, np.full_like(image, 80), 10) is None
    assert _repeat_crown(tree, image, np.roll(image, 35, axis=1), 10) is None
    trees = [replace(tree, id=str(i)) for i in range(90)]
    newer = trees[:75] + [replace(tree, id=f"extra{i}") for i in range(15)]
    with pytest.raises(TreeReviewRequired):
        check_tree_changes(MapObjectResult(trees=trees), MapObjectResult(trees=newer), image, 10)
