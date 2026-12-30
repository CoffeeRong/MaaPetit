"""An image with no trusted coordinates must never become an island."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action import island_map as action
from maapetit.agent.navigation.island_cache import IslandCacheStore, default_overrides
from maapetit.agent.navigation.jump_edges import HeightTerrain
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject, merge_objects_incremental
from maapetit.agent.navigation.map_panorama import StitchedPanorama
from maapetit.agent.navigation.scan_registration import ScanRegistrationError, TreeReviewRequired, check_tree_changes
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid


@pytest.mark.parametrize("score", [0., .25, float("nan"), float("inf"), True, 2., .88, 1.1])
@pytest.mark.parametrize("changed", [False, True])
def test_world_locked_grids_neither_drift_pins_nor_accept_visual_size_alone(tmp_path, monkeypatch, score, changed):
    from maapetit.agent.navigation import flat_map, game_cache_map

    unit = action.RECT_CELL_PX
    lines = (0., 128., 256., 384., 512.)
    grid = flat_map.ChunkGrid(lines, lines, 128., 128.)
    world = SimpleNamespace(grid=SimpleNamespace(width=64, height=64, gx_min=16, gz_min=32, meters_per_cell=.6),
                            nav=SimpleNamespace(height=np.ones((64, 64))),
                            layers={"Beach": SimpleNamespace(mask=np.zeros((64, 64), bool))})
    meta = dict(stitch_mode="flat_wasd_rows", scale=1., game_cache=dict(
        uid="a", scene=2, map_id=3, snapshot="f" * 24, snapshot_version=2), world_grid=vars(world.grid))
    image = np.random.default_rng(61).integers(50, 230, (512, 512, 3), dtype=np.uint8)
    store = IslandCacheStore(tmp_path)
    store.save_pano("home", cv2.resize(image, (unit*64, unit*64)))
    old = dict(meta, tile_px=unit, flat_rectified=True, chunk_grid={**grid.to_dict(), "world_score": .91})
    if changed:
        old["game_cache"] = dict(meta["game_cache"], snapshot="e" * 24)
    store.save_meta("home", old)
    # Across a repeated scan, evidence measured in cells must not depend
    # on the saved pixel density. Two competing IDs must stay unresolved.
    def tree(uid, x):
        return TreeObject(uid, x, 96, x, 125, "plain", False, .95, 1., (int(x)-23, 70, 46, 51))

    original = [tree(f"t{i}", i*128) for i in range(1, 12)]
    store.save_objects("home", MapObjectResult(trees=original))
    store.save_overrides("home", {**default_overrides(), "map_pins": [dict(x=96, y=80, name="gate")]})
    edits = store.load_overrides("home")
    monkeypatch.setattr(flat_map, "detect_chunk_grid", lambda _: grid)
    monkeypatch.setattr(game_cache_map, "align_chunk_grid_to_world", lambda *a, **kw: (grid, (-3, 4), score))
    monkeypatch.setattr(action, "filter_objects_by_nav_world", lambda objects, *a, **kw: objects)
    monkeypatch.setattr(action, "terrain_evidence", lambda *args: {"confirmed": True})
    monkeypatch.setattr(action, "attach_terrain", lambda *a, **kw: True)
    monkeypatch.setattr(action, "_align_panorama_shift", lambda *a: (True, 20., -8., .95))
    updated = [tree("one", 128 + .8*unit), tree("two", 250), tree("three", 262)]
    detector = SimpleNamespace(detect=lambda *a, **kw: MapObjectResult(trees=updated))

    def assemble():
        return action._assemble_island_scan(
            SimpleNamespace(log=lambda *a, **kw: None), store=store, island_id="home",
            source=StitchedPanorama(image, meta, None), detector=detector, resolution_px=6,
            cache_world=world, chosen_cache=object(), rect_cfg=action.RectifyConfig(), h_rect=np.eye(3),
            preserve=True,
        )

    if changed:
        # A verified square grid cannot transfer edits to a new terrain snapshot.
        target = store.resolve_import_id("home", meta)
        assert target != "home" and store.load_overrides(target) == default_overrides()
        with pytest.raises(ScanRegistrationError, match="WorldGridChanged"):
            assemble()
        assert store.load_meta("home") == old
    elif score in (.88, 1.1):
        scan = assemble()
        assert scan.meta["align_shift_xy"] == [0., 0.]
        assert scan.overrides == edits
        assert "grid_check" in scan.meta
        assert scan.objects.trees[0].id == "t1"
        assert "t2" not in {t.id for t in scan.objects.trees}
        assert scan.review and scan.review.lost == 10
    else:
        with pytest.raises(ScanRegistrationError, match="GridAlignmentUnavailable"):
            assemble()
    assert store.load_overrides("home") == edits


def test_large_tree_loss_writes_only_a_difference_preview(tmp_path):
    store = IslandCacheStore(tmp_path)
    stored = np.full((360, 640, 3), 100, np.uint8)
    store.save_pano("home", stored)
    trees = [TreeObject(str(i), i*45, 100, i*45, 122, "plain", False, .9, 1., (i*45, 90, 23, 30))
             for i in range(1, 12)]
    old = MapObjectResult(trees=trees[:10])
    image = np.full_like(stored, 140)
    check_tree_changes(old, MapObjectResult(trees=trees[:7]), image, 10)
    merged = merge_objects_incremental(old, MapObjectResult(trees=trees[:5] + trees[10:]))
    with pytest.raises(TreeReviewRequired) as caught:
        check_tree_changes(old, merged, image, 10)
    assert caught.value.lost == 5
    messages = []
    result = action._scan_rejected(SimpleNamespace(log=messages.append), store, "home", "home",
                                   caught.value, None, preview=image)
    assert not result.succeeded and result.reason == "TreeReviewRequired"
    preview = cv2.imdecode(np.fromfile(tmp_path / "unregistered-preview.png", np.uint8), 1)
    assert np.all(image == 140) and np.all(preview[100, 45] == 140)
    assert preview[100, 270, 2] > 215 and preview[100, 515, 0] > 210
    np.testing.assert_array_equal(store.load_pano("home"), stored)
    assert "10" in messages[0] and "6" in messages[0]


@pytest.mark.parametrize("coverage", [None, "1.0", True, float("nan"), float("inf"), 1.001, .989])
def test_review_copy_requires_measured_shoreline_fraction(coverage):
    mask = np.zeros((16, 16), np.uint8)
    grid = WeightedTraversableGrid(np.ones(mask.shape, np.float32), mask.copy(), mask, resolution_px=10,
                                   terrain=HeightTerrain(mask.astype(np.float32), .6))
    scan = action._IslandScan(
        np.full((160, 160, 3), 110, np.uint8), MapObjectResult(), grid, default_overrides(),
        {"scan_alignment": {"beach_coverage": coverage}},
    )
    assert not scan.can_publish_review()


@pytest.mark.parametrize("mode", ["camera", "flat"])
@pytest.mark.parametrize("problem", ["", "terrain", "shoreline", "blocked", "edits", "io"])
def test_only_a_complete_grid_can_be_saved_as_a_review_copy(tmp_path, problem, mode, monkeypatch):
    store = IslandCacheStore(tmp_path / "islands")
    store.save_meta("home", {"map_revision": "original", "planet_name": "home"})
    edits = dict(default_overrides(), revision=4, tree_marks={"a": "fruit"})
    store.save_overrides("home", edits)
    image = np.full((160, 160, 3), 110, np.uint8)
    mask = np.zeros((16, 16), np.uint8)
    grid = WeightedTraversableGrid(np.ones(mask.shape, np.float32), mask.copy(), mask, resolution_px=10,
                                   terrain=HeightTerrain(mask.astype(np.float32), .6))
    if problem == "terrain":
        grid.terrain = None
    if problem == "blocked":
        grid.cost[:] = np.inf
    if problem == "edits":
        store.save_overrides("home", dict(edits, revision=5))
    if problem == "io":
        def fail(*args, **kwargs):
            raise OSError("write failed")
        monkeypatch.setattr(IslandCacheStore, "save_objects", fail)
    before = {f.name: f.read_bytes() for f in store.island_dir("home").iterdir()}
    objects = MapObjectResult(trees=[TreeObject("a", 44, 50, 45, 70, "plain", False, .8, 1., (33, 38, 22, 24))])
    meta = {"scan_alignment": {"beach_coverage": .7 if problem == "shoreline" else 1.}}
    if mode == "flat":
        from maapetit.agent.navigation.flat_map import ChunkGrid
        grid_meta = ChunkGrid((0., 160.), (0., 160.), 160., 160.).to_dict()
        grid_meta["world_score"] = .25 if problem == "shoreline" else .89
        meta = dict(stitch_mode="flat_wasd_rows", tile_px=10., flat_rectified=True, chunk_grid=grid_meta,
                    world_grid=dict(width=16, height=16), game_cache=dict(
                        uid="test", scene=1, map_id=2, snapshot="d" * 24, snapshot_version=2))
    scan = action._IslandScan(image, objects, grid, edits, meta, action._TreeReview("original", 4, 11, 10, image))
    ready, history = [], []
    progress = SimpleNamespace(stage=lambda _: None, ready=lambda *args: ready.append(args))

    def publish():
        return action._save_review_copy(
            SimpleNamespace(log=lambda _: None), store, "home", "home", image, scan,
            history=SimpleNamespace(finish=lambda *args: history.append(args)), ticket="capture",
            progress=progress, diagnostics=None,
        )

    if problem:
        errors = {"edits": "MapChanged", "io": "CopyFailed"}
        with pytest.raises(ScanRegistrationError, match=errors.get(problem, "TerrainUnavailable")):
            publish()
        assert not ready and not history and list(store.root.iterdir()) == [store.island_dir("home")]
    else:
        result = publish()
        assert result.succeeded and result.reason == "readyForReview" and result.fruit_count == 1
        assert result.island_id != "home" and ready[0][0] == result.island_id
        assert history == [("capture", "readyForReview")]
        assert store.load_meta(result.island_id)["tree_review_of"] == "home"
        assert store.load_grid(result.island_id).terrain is not None
        assert store.load_overrides(result.island_id) == edits
        assert (store.root / "unregistered-preview.png").exists()
    assert store.list_island_ids() == ["home"]
    assert before == {f.name: f.read_bytes() for f in store.island_dir("home").iterdir()}


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_unregistered_scan_only_writes_a_preview(tmp_path, existing, missing):
    store = IslandCacheStore(tmp_path)
    messages = []
    runtime = SimpleNamespace(log=messages.append)
    sid = "island"
    if existing:
        store.save_pano(sid, np.full((360, 400, 3), 119, np.uint8))
        store.save_meta(sid, {"island_id": sid, "map_revision": "trusted"})
        store.save_overrides(sid, {**default_overrides(), "map_pins": [{"x": 80, "y": 50, "name": "home"}]})
    original = {p: p.read_bytes() for p in store.island_dir(sid).glob("*")}
    image = np.full((360, 400, 3), (143, 220, 229), np.uint8)
    meta = {"stitch_mode": "planar_grid", "scale": 1., "zoom": "max", "already_cropped_valid": True}
    beach = np.zeros((48, 54), bool)
    beach[4:42, 4:10] = True
    world = SimpleNamespace(layers={"Beach": SimpleNamespace(mask=beach)}, nav=SimpleNamespace(height=beach * 1.))
    detector = SimpleNamespace(detect=lambda *_args, **_kwargs: MapObjectResult())
    with pytest.raises(ScanRegistrationError) as caught:
        action._assemble_island_scan(
            runtime, store=store, island_id=sid, source=StitchedPanorama(image, meta, None),
            detector=detector, resolution_px=6, cache_world=world, chosen_cache=None if missing else object(),
            rect_cfg=action.RectifyConfig(), h_rect=np.eye(3), preserve=existing,
        )
    reason = "TerrainUnavailable" if missing else "ShorelineMismatch"
    assert str(caught.value) == reason
    result = action._scan_rejected(runtime, store, sid, "home", reason, None, preview=image)
    assert not result.succeeded and result.reason == reason
    assert store.list_island_ids() == ([sid] if existing else [])
    assert {p: p.read_bytes() for p in store.island_dir(sid).glob("*")} == original
    preview = tmp_path / "unregistered-preview.png"
    np.testing.assert_array_equal(cv2.imdecode(np.fromfile(preview, np.uint8), 1), image)
    assert store.load_grid("unregistered-preview") is None
    assert store.load_meta("unregistered-preview") is None
    assert not store.island_dir("unregistered-preview").exists()
    store.update_scan_preview(None)
    assert not preview.exists()


def test_preview_io_error_preserves_the_underlying_failure(tmp_path, monkeypatch):
    store = IslandCacheStore(tmp_path)
    messages = []
    runtime = SimpleNamespace(log=messages.append)

    def fail(_image):
        raise OSError("disk full")

    monkeypatch.setattr(store, "update_scan_preview", fail)
    result = action._scan_rejected(runtime, store, "home", "home", "CoastClipped", None,
                                   preview=np.zeros((50, 50, 3), np.uint8))
    assert result.reason == "CoastClipped"
    assert any("disk full" in m for m in messages) and not store.list_island_ids()
