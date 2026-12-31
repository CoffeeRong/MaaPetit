"""Tree review must not depend on a live game, or mutate a saved map."""
from dataclasses import replace
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action.island_workspace import handle
from maapetit.agent.navigation.island_cache import (
    IslandCacheStore, default_overrides, filter_target_trees, reviewed_trees,
)
from maapetit.agent.navigation.map_objects import BuildingObject, MapObjectResult, TreeObject
from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.navigation.terrain_layers import add_tree_obstacles
from maapetit.agent.navigation.tree_canopy import recheck_registered_trees
from maapetit.agent.navigation.tree_review import _same_image, merge_scan_trees, redetect_saved_trees
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid


def tree(uid, x=70):
    return TreeObject(uid, x, 70, x, 90, "plain", False, .9, 1., (x-14, 56, 28, 28))


def test_tree_corrections_are_reversible_and_do_not_force_task_selection(tmp_path):
    store = IslandCacheStore(tmp_path)
    raw = [tree("a"), tree("b", 95), tree("c", 135)]
    marks = dict(a="fruit", b="ignore", c="plain", unknown="house")
    store.save_overrides("one", dict(tree_marks=marks, excluded_ids=["c"], forced_ids=["b"]))
    edits = store.load_overrides("one")
    assert edits["tree_marks"] == dict(a="fruit", b="ignore", c="plain")
    assert [t.id for t in filter_target_trees(raw, mode="fruit_only", overrides=edits)] == ["a"]
    assert not filter_target_trees(raw, mode="plain_only", overrides=edits)
    assert [t.id for t in reviewed_trees(raw, edits)] == ["a", "c"]
    assert store.load_overrides("two")["tree_marks"] == {}
    store.save_overrides("one", dict(edits, tree_marks={}))
    assert reviewed_trees(raw, store.load_overrides("one")) == raw
    assert all(t.species == "plain" for t in raw)


def test_tree_marks_do_not_jump_to_neighbor_or_recycle_retired_id():
    edits = dict(default_overrides(), tree_marks={"oak": "ignore", "tree_0001": "fruit"})
    old = MapObjectResult(trees=[tree("oak")])
    fresh = MapObjectResult(trees=[tree("detection", 83)])
    merged = merge_scan_trees(old, fresh, edits, radius=16, cell=10)
    new, = reviewed_trees(merged.trees, edits)
    assert new.id not in edits["tree_marks"] and new.species == "plain"
    moved = MapObjectResult(trees=[tree("detection", 74)])
    assert not reviewed_trees(merge_scan_trees(old, moved, edits, radius=16, cell=10).trees, edits)


def test_same_pixels_retain_independent_crown_evidence_but_new_capture_requires_a_match():
    prior = MapObjectResult(trees=[
        replace(tree("a"), detector="overlap_crown"),
        replace(tree("b", 110), detector="registered_crown"),
        replace(tree("c", 150), detector="scan_crown_v2"),
    ])
    fresh = MapObjectResult(trees=[tree("near", 71), tree("new", 200)])
    edits = dict(default_overrides(), tree_marks={"a": "ignore"})
    saved = _same_image(prior, fresh, edits, 10)
    assert [t.x for t in reviewed_trees(saved.trees, edits)] == [110, 200]
    assert [t.x for t in reviewed_trees(saved.trees, {})] == [70, 110, 200]
    recaptured = merge_scan_trees(prior, fresh, edits, radius=10, cell=10)
    assert [t.x for t in reviewed_trees(recaptured.trees, edits)] == [200]


@pytest.mark.parametrize("unit", [7, 10, 16])
def test_unwarped_group_survives_interpolation_and_manual_marks_only_on_the_same_map(unit):
    row = [replace(tree(f"prior_{j}", 100+2*unit*j), detector="local_crown") for j in range(6)]
    edits = dict(default_overrides(), tree_marks={"prior_2": "ignore", "prior_4": "fruit"})
    original = MapObjectResult(trees=row)
    # The resampled image has lost one exposed stem and moved the other tips.
    fresh = MapObjectResult(trees=[tree("fresh"+str(j), pt.x+unit/3) for j, pt in enumerate(row[1:])])
    merged = _same_image(original, fresh, edits, unit, registered=True)
    active = reviewed_trees(merged.trees, edits)
    assert {pt.id for pt in active} == {pt.id for j, pt in enumerate(row) if j != 2}
    assert next(t for t in active if t.id == "prior_4").species == "fruit"
    assert row[4].species == "plain" and not row[0].removed
    for recaptured in (_same_image(original, fresh, edits, unit),
                       merge_scan_trees(original, fresh, edits, radius=unit, cell=unit)):
        assert "prior_0" not in {t.id for t in reviewed_trees(recaptured.trees, edits)}


@pytest.mark.parametrize("unit", [6, 11, 16, 24])
@pytest.mark.parametrize("count", [4, 7, 27])
@pytest.mark.parametrize("horizontal", [True, False])
def test_same_image_rechecks_roof_pixels_without_losing_crowns_in_empty_corners(unit, count, horizontal):
    # Adjacent crowns can share a roof's bounding box but not its footprint.
    # The footprint is stored in a different resolution and survives a file round trip.
    mask = np.ones((count, 2*count), np.uint8)
    mask[count//2:, count:] = 0
    if not horizontal:
        mask = mask.T
    x, y = 9*unit, 4*unit
    w, h = (12*unit, 6*unit) if horizontal else (6*unit, 12*unit)
    building = BuildingObject("roof", x+w/2, y+h/2, (x, y, w, h), .75*w*h, mask=mask)
    vacant = replace(tree("prior"), x=x+.84*w, y=y+.78*h)
    filled = replace(tree("roof-hit"), x=x+.25*w, y=y+.25*h)
    fresh = MapObjectResult(trees=[filled, replace(vacant, id="current")])
    edits = default_overrides()
    for saved, expected in ((BuildingObject.from_dict(building.to_dict()), [vacant.id]),
                            (replace(building, mask=None), [])):
        prior = MapObjectResult(trees=[vacant], buildings=[saved])
        for _ in range(2):
            prior = _same_image(prior, fresh, edits, unit)
            assert [t.id for t in reviewed_trees(prior.trees, edits)] == expected


def test_redetection_never_opens_terrain_or_leaves_a_jump_through_a_trunk(tmp_path):
    mask = np.zeros((3, 5), np.uint8)
    jumps = JumpTable.from_rows([(6, 7, 3., 0), (7, 8, 3., 1), (6, 8, 4., 2), (0, 1, 3., 0)])
    grid = WeightedTraversableGrid(np.ones_like(mask, np.float32), mask, mask.copy(), resolution_px=10,
                                   terrain=HeightTerrain(np.zeros_like(mask, np.float32), .6, jumps))
    grid.cost[2, 4] = np.inf
    add_tree_obstacles(grid, [replace(tree("a"), trunk=(25., 15.), bbox=(20, 10, 10, 10))])
    store = IslandCacheStore(tmp_path)
    store.save_grid("copy", grid)
    loaded = store.load_grid("copy")
    assert not loaded.is_walkable(4, 2) and not loaded.is_walkable(2, 1)
    assert loaded.terrain.jumps.edges == {(0, 1)}
    assert loaded.terrain.jumps.kinds == {"up": 1, "down": 0, "gap": 0}


def test_projected_crown_uses_old_template_and_requires_new_evidence():
    old = MapObjectResult(trees=[tree("a")])
    world = SimpleNamespace(grid=None, polygons=(), clearance_polygons=())
    before = np.zeros((140, 190, 3), dtype=np.uint8)
    # Textured golden crown outside the automatic pine hue band.
    before[50:90, 50:90, 2] = np.random.default_rng(37).integers(60, 250, size=(40, 40))
    before[50:90, 50:90, 1] = before[50:90, 50:90, 2] // 2
    after = np.roll(before, 32, axis=1)
    projected = replace(old, trees=[tree("a", 102)])

    def recover(frame, label, positions=projected):
        return recheck_registered_trees(old, MapObjectResult(), before, frame, world, 10,
                                        projected=positions, marks={"a": label}).trees

    assert not recover(after, "plain", old)
    assert not recover(after, "ignore")
    assert not recover(np.zeros_like(after), "plain")
    recovered, = recover(after, "fruit")
    assert (recovered.x, recovered.y) == (102, 70) and recovered.bbox == projected.trees[0].bbox


def test_overlapping_views_support_a_pine_above_a_bright_neighbor_but_not_a_tile():
    prior = MapObjectResult(trees=[tree("pine")])
    world = SimpleNamespace(grid=None, polygons=(), clearance_polygons=())
    before = np.full((140, 140, 3), 215, np.uint8)
    # The lower half includes a second, brighter row. The usual pine
    # light-to-shadow gradient cannot identify this tree on its own.
    cv2.circle(before, (70, 67), 20, (40, 142, 34), -1)
    cv2.circle(before, (69, 61), 13, (55, 192, 63), -1)
    cv2.rectangle(before, (54, 84), (86, 105), (52, 238, 206), -1)

    def run(image, offsets):
        full = image[18:122, 18:122]
        views = SimpleNamespace(patches=lambda *_: (np.roll(full, i, axis=1) for i in offsets))
        return recheck_registered_trees(prior, MapObjectResult(), image, image, world, 16,
                                        views=views, alignment=object()).trees

    assert not run(before, [0])
    assert not run(before, [-8, 8])
    recovered, = run(before, [-1, 1])
    assert recovered.detector == "overlap_crown" and recovered.x == 70
    tile = np.full_like(before, 215)
    cv2.rectangle(tile, (50, 50), (90, 90), (30, 180, 228), -1)
    assert not run(tile, [-1, 1])


def test_tree_history_is_scoped_and_never_grants_permission(tmp_path):
    root = tmp_path / "islands"
    history = tmp_path / "scan-history"
    history.mkdir()
    for i, (island, status) in enumerate((("a", "TreeReviewRequired"), ("b", "TreeReviewRequired"), ("a", "ok"))):
        (history / f"{i}.json").write_text(json.dumps(dict(id=str(i), island=island, time=i, status=status)))
    data = handle(root, {"action": "treeHistory", "island": "a"})
    assert data == dict(scans=[dict(id="0", time=0, tiles=0)], access="ask")
    request = dict(action="redetectTrees", island="a", revision="v1", edits=0)
    with pytest.raises(ValueError, match="InvalidScan"):
        handle(root, dict(request, id="1"))
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        handle(root, dict(request, id="0"))
    with pytest.raises(ValueError, match="MapChanged"):
        handle(root, request)
    assert not (tmp_path / "runtime").exists()


def test_saved_tree_review_rejects_old_revision_or_missing_pixels(tmp_path):
    store = IslandCacheStore(tmp_path)
    store.save_meta("one", {"map_revision": "v2"})
    store.save_overrides("one", {"revision": 4})
    for revision, edits in [("v1", 4), ("v2", 3)]:
        with pytest.raises(ValueError, match="MapChanged"):
            redetect_saved_trees(store, "one", revision, edits)
    with pytest.raises(ValueError, match="InvalidScan"):
        redetect_saved_trees(store, "one", "v2", 4)
    assert list(tmp_path.iterdir()) == [tmp_path / "one"]


def test_edit_during_tree_review_discards_staging_and_keeps_failed_preview(tmp_path):
    store = IslandCacheStore(tmp_path / "islands")
    store.save_meta("old", {"map_revision": "v1"})
    store.update_scan_preview(np.zeros((8, 8, 3), np.uint8))
    with pytest.raises(ValueError, match="MapChanged"):
        with store.stage_copy("old", "new", "v1", 0) as staging:
            staging.save_meta("new", {"map_revision": "v2"})
            store.save_overrides("old", {"revision": 1, "tree_marks": {"a": "plain"}})
    assert not store.island_dir("new").exists()
    assert store.load_overrides("old")["tree_marks"] == {"a": "plain"}
    assert (store.root / "unregistered-preview.png").is_file()
    assert list(tmp_path.iterdir()) == [store.root]


@pytest.mark.parametrize("axis", [-1, 1])
@pytest.mark.parametrize("kind", ["fruit", "plain", "ignore"])
def test_marks_follow_only_mutual_unambiguous_evidence(axis, kind):
    from itertools import permutations

    for unit in (6, 10, 16):
        edits = dict(default_overrides(), tree_marks={"marked": kind})
        previous = MapObjectResult(trees=[tree("marked", 100)])
        # Two equally close crowns and no visible trunks. Detection order is not evidence.
        for pair in permutations((tree("one", 100-unit//2), tree("two", 100+unit//2))):
            result = merge_scan_trees(previous, MapObjectResult(trees=list(pair)), edits, radius=unit, cell=unit)
            assert "marked" not in {t.id for t in result.trees}
            assert len(set(t.id for t in result.trees)) == 2
        # One crown cannot disambiguate two old neighbours by list order either.
        neighbour = tree("neighbour", 100+axis*unit)
        for pair in permutations((tree("marked", 100), neighbour)):
            new = MapObjectResult(trees=[tree("now", 100+axis*unit//2)])
            result = merge_scan_trees(MapObjectResult(trees=list(pair)), new, edits, radius=unit, cell=unit)
            assert result.trees[0].id not in {"marked", "neighbour"}
        # Consistent translated trunks are independent of crown order.
        old = replace(tree("marked", 100), trunk=(100., 86.))
        tip = 100 + axis*unit
        good = replace(tree("one", tip + unit//2), trunk=(tip, 87.))
        bad = replace(tree("two", tip), trunk=(tip+2*unit, 86.))
        for pair in permutations((good, bad)):
            merged = merge_scan_trees(MapObjectResult(trees=[old]), MapObjectResult(trees=list(pair)), edits,
                                      shift=(axis*unit, 0.), radius=unit, cell=unit)
            assert [t.trunk for t in merged.trees if t.id == "marked"] == [good.trunk]
