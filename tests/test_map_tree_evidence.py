"""来自两个通行面的树干和地图树冠只能在同一坐标系配对。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation.game_cache import (
    BtidLayerMask, GameCacheWorld, NavGrid, NavPolygon, WorldGrid, load_game_cache_set,
)
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.tree_anchors import trunk_candidates
from maapetit.agent.navigation.tree_canopy import confirm_scan_trees
from tests.test_game_cache import build_nvdb, build_tile, poly_bytes
from tests.test_next_patrol_logging import island
from maapetit.agent.next.l4.patrol.plan import preview_patrol


def test_second_surface_is_opt_in_and_never_replaces_primary(tmp_path: Path):
    verts = [(0., 0., 0.), (2., 0., 0.), (2., 0., 2.), (0., 0., 2.)]
    tile0 = build_tile(verts, [poly_bytes((0, 1, 2), flags=1)])
    tile1 = build_tile(verts, [poly_bytes((0, 1, 2, 3), flags=16)])
    nav = tmp_path / "synthetic.nvdb"
    data = build_nvdb([tile0], extra_surfaces=((b"NavmeshSurface_1", [tile1]),))
    nav.write_bytes(data)
    default = load_game_cache_set(nav, {})
    assert not default.clearance_polygons
    world = load_game_cache_set(nav, {}, include_clearance=True)
    assert world.polygons == default.polygons and world.clearance_polygons[0].flags == 16
    for single in (data[:-12], build_nvdb([tile0])):
        nav.write_bytes(single)
        fallback = load_game_cache_set(nav, {}, include_clearance=True)
        assert not fallback.clearance_polygons and fallback.polygons == default.polygons


def _world():
    grid = WorldGrid(width=16, height=16)
    shape = (grid.height, grid.width)
    nav = NavGrid(np.zeros(shape, np.float32), np.ones(shape, np.uint16), np.ones(shape, np.float32))

    def tile(left, top, right, bottom):
        points = ((left, top), (left, bottom), (right, bottom), (right, top))
        vertices = []
        for col, row in points:
            x, z = grid.cell_to_world(col - .5, row - .5)
            vertices.append((x, 0., z))
        return NavPolygon(tuple(vertices))

    def floor(radius):
        a, b = 8 - radius, 8 + radius
        return (tile(0, 0, 16, a), tile(0, b, 16, 16), tile(0, a, a, b), tile(b, a, 16, b))

    return GameCacheWorld(grid, None, "", floor(.75), nav, {}, floor(1.))


def test_only_compact_dual_surface_holes_on_level_dry_land_survive():
    world = _world()
    assert np.allclose(trunk_candidates(world), [(8, 8)], atol=.09)
    assert trunk_candidates(replace(world, clearance_polygons=world.polygons)) == []
    assert trunk_candidates(replace(world, clearance_polygons=())) == []
    world.nav.height[8, 9] = .6
    assert trunk_candidates(world) == []
    world.nav.height[8, 9] = 0
    wet = np.zeros_like(world.nav.height, dtype=bool)
    wet[7, 7] = True
    for name in ("Fishing", "SeaCatchingArea", "Cliff", "Farmland"):
        world.layers = {name: BtidLayerMask(name, (), wet)}
        assert not trunk_candidates(world)


@pytest.mark.parametrize("cell", [8, 16, 32])
def test_crown_recovers_missing_marker_without_promoting_lawn_or_post(cell):
    world = _world()
    frame = np.full((16 * cell, 16 * cell, 3), (130, 205, 145), dtype=np.uint8)
    result = MapObjectResult()
    assert not confirm_scan_trees(result, frame, world, cell).trees
    cv2.rectangle(frame, (7*cell, 6*cell), (9*cell, 8*cell), (30, 160, 205), -1)
    assert not confirm_scan_trees(result, frame, world, cell).trees
    frame[:] = (195, 236, 245)
    for y in range(5*cell, 8*cell):
        half = round(cell * (.94 - .17 * ((y / cell) - 6.5)**2))
        frame[y, 8*cell-half:8*cell+half] = (50, 215 - round(100 * (y / cell - 5) / 3), 50)
    # A shaded actor at ground level can share the same silhouette as a crown.
    actor = np.roll(frame, round(cell*1.5), axis=0)
    body = actor[:, :, 0] == 50
    actor[body, 2] = actor[body, 1]
    actor[body, 1] = actor[body, 1] * .65
    assert not confirm_scan_trees(result, actor, world, cell).trees
    recovered = confirm_scan_trees(result, frame, world, cell)
    assert len(recovered.trees) == 1
    tree = recovered.trees[0]
    assert tree.trunk_xy == pytest.approx((8 * cell, 8 * cell), abs=cell / 10)
    assert tree.y < tree.trunk_xy[1] and tree.species == "plain" and not tree.has_fruit_now
    assert len(confirm_scan_trees(recovered, frame, world, cell).trees) == 1
    assert confirm_scan_trees(result, frame[:-1], world, cell) is result


def test_saturated_crown_requires_a_real_trunk_and_shadow_below_the_bright_face():
    world = _world()
    image = np.full((256, 256, 3), (169, 246, 252), np.uint8)
    # The flat top alone could also be paving. A compact trunk and a
    # distinctly darker underside disambiguate the bright fruit canopy.
    image[90:122, 112:144] = (45, 238, 224)
    empty = MapObjectResult()
    assert not confirm_scan_trees(empty, image, world, 16).trees
    image[122:140, 115:141] = (27, 87, 96)
    assert not confirm_scan_trees(empty, image, replace(world, clearance_polygons=()), 16).trees
    trees = confirm_scan_trees(empty, image, world, 16).trees
    assert len(trees) == 1 and trees[0].species == "fruit"
    assert trees[0].trunk_xy == pytest.approx((128, 128), abs=1.6)


def test_no_ambiguous_pairing_or_clobbering_existing_appearance():
    world = _world()
    frame = np.zeros((256, 256, 3), dtype=np.uint8)
    tree = TreeObject("A", 110, 104, 112, 140, "fruit", True, .86, 3., (96, 90, 28, 32))
    pair = MapObjectResult(trees=[tree, replace(tree, id="B", x=146)])
    assert not any(t.trunk for t in confirm_scan_trees(pair, frame, world, 16).trees)
    original = MapObjectResult(trees=[tree])
    anchored = confirm_scan_trees(original, frame, world, 16).trees[0]
    assert anchored.trunk and anchored.trunk_xy != (tree.x, tree.y)
    assert (anchored.x, anchored.y, anchored.species, anchored.has_fruit_now) == (110, 104, "fruit", True)
    assert TreeObject.from_dict(anchored.to_dict()).trunk_xy == pytest.approx(anchored.trunk_xy, abs=.01)
    assert TreeObject.from_dict(tree.to_dict()).trunk_xy == (110, 104)
    for bad in ([float("nan"), 112], ["x"], [-1, 3], [1e30, 123]):
        assert TreeObject.from_dict({**tree.to_dict(), "trunk": bad}).trunk is None


def test_personal_navigation_blocks_also_protect_the_trunk(tmp_path: Path):
    store, selection = island(tmp_path)
    cid = selection["island_id"]
    objects = store.load_objects(cid)
    objects.trees[0].trunk = (88, 96)
    store.save_objects(cid, objects)
    store.save_overrides(cid, {"revision": 1, "nav_blocks": [[80, 90, 16, 14]]})
    preview = preview_patrol(store, {**selection, "overrides_revision": 1})
    row = next(s for s in preview["sites"] if s["id"] == "A")
    assert row["state"] == "excluded"
