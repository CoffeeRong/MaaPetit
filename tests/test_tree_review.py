"""Tree review must not depend on a live game, or mutate a saved map."""
from dataclasses import replace
import json
from types import SimpleNamespace

import numpy as np
import pytest

from maapetit.agent.action.island_workspace import handle
from maapetit.agent.navigation.island_cache import (
    IslandCacheStore, default_overrides, filter_target_trees, reviewed_trees,
)
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.navigation.terrain_layers import add_tree_obstacles
from maapetit.agent.navigation.tree_canopy import recheck_registered_trees
from maapetit.agent.navigation.tree_review import merge_scan_trees, redetect_saved_trees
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
