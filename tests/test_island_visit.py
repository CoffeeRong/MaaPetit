"""Visiting an island cannot transfer ownership from a cache or a previous scan."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.action import island_map as action
from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.map_rectify import match_existing_island_id
from maapetit.agent.navigation.scan_history import ScanHistory
from maapetit.agent.navigation.tree_review import redetect_saved_trees
from maapetit.agent.navigation.v2_contracts import NavPlanError
from maapetit.agent.next.l4.island_route import IslandRouteMap


@pytest.fixture
def visit(tmp_path, monkeypatch):
    from maapetit.agent.action import _flat_wasd

    store = IslandCacheStore(tmp_path / "islands")
    runtime = Mock(stopped=False)
    center = np.full((720, 1280, 3), 120, np.uint8)
    session = SimpleNamespace(open=lambda *a, **kw: nullcontext(center))
    image = np.random.default_rng(27).integers(30, 225, (368, 512, 3), np.uint8)
    tree = TreeObject("a", 180., 115., 185., 122., "plain", False, .92, 3., (172, 103, 16, 24))
    detector = Mock()
    detector.detect.return_value = MapObjectResult(trees=[tree])

    def stitch(cache, mode):
        cache._set_pano_images(image)
        cache.meta = dict(stitch_mode=mode, tile_count=6, scale=1., already_cropped_valid=True, zoom="max")
        return True

    monkeypatch.setattr(action, "horizontal_scale_of", lambda *_: 1.)
    monkeypatch.setattr(action, "read_planet_name", lambda *_: "island")
    monkeypatch.setattr(action, "_scan_views", lambda *_: (center, center))
    monkeypatch.setattr(action, "locate_player_on_pano_detailed", lambda *a, **kw: None)
    monkeypatch.setattr(action, "_sweep_2d_rectified", lambda c, *a, **k: stitch(c, "planar_grid"))
    monkeypatch.setattr(_flat_wasd, "capture_wasd", lambda *a, **kw: [[image]])
    monkeypatch.setattr(_flat_wasd, "stitch_wasd", lambda rows, c, *a, **kw: stitch(c, "flat_wasd_rows"))
    calibrate = Mock(side_effect=AssertionError("a visual map cannot move the player"))
    monkeypatch.setattr(action, "run_safe_auto_calibration", calibrate)

    def capture(mode="pano"):
        return action.run_island_map_init(
            runtime, cache_root=store.root, map_session=session, detector=detector,
            run_calibration=True, export_diagnostic=False, map_source=mode,
        )

    return store, center, capture


@pytest.mark.parametrize("mode", ["pano", "flat_scan"])
@pytest.mark.parametrize("permission", ["ask", "denied", "allowed"])
def test_standalone_scan_is_usable_without_ever_discovering_a_cache(visit, mode, permission, monkeypatch):
    store, center, capture = visit
    if permission != "ask":
        CacheAccess(store.root).decide(permission)
    spy = Mock(side_effect=AssertionError("no implicit cache access"))
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", spy)
    result = capture(mode)
    assert result.succeeded and result.reason == "visual_ready"
    assert result.tree_count == 1 and not result.calibrated
    key = result.island_id
    meta = store.load_meta(key)
    assert meta["map_source"] == "visual" and meta["has_terrain"] is False
    assert not {"game_cache", "world_grid", "scan_alignment", "meters_per_pixel", "grid_sha256"} & meta.keys()
    assert store.load_pano(key).shape[:2] == (meta["pano_h"], meta["pano_w"])
    assert store.load_objects(key).trees[0].id == "a"
    assert not store.list_island_ids()
    assert match_existing_island_id(store.root, "island", center) is None
    assert store.load_grid(key) is None
    assert not (store.island_dir(key) / "cache_terrain.png").exists()
    with pytest.raises(NavPlanError, match="VisualOnly"):
        IslandRouteMap.load(store, key)
    spy.assert_not_called()
    if mode == "pano":
        monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", lambda root: [])
        assert ScanHistory(store.root).catalog()["scans"][0]["status"] == "visual_ready"


def test_same_name_center_and_account_cannot_overwrite_prior_visual_marks(visit, monkeypatch):
    store, _, capture = visit
    result = capture()
    assert result.succeeded
    first = result.island_id
    meta = store.load_meta(first)
    edits = {"revision": 1, "tree_marks": {"a": "fruit"}, "map_pins": [{"name": "kept", "x": 2, "y": 3}]}
    store.save_overrides(first, edits)
    again = capture()
    assert again.succeeded and again.island_id != first
    assert not store.load_overrides(again.island_id)["tree_marks"]
    monkeypatch.setattr("maapetit.agent.navigation.tree_review.ClassicalVoxelObjectDetector.detect",
                        lambda *a, **kw: store.load_objects(first))
    copy = redetect_saved_trees(store, first, map_revision(meta), 1)["island"]
    assert store.load_meta(copy)["map_source"] == "visual" and store.load_grid(copy) is None
    assert store.load_overrides(copy)["tree_marks"] == edits["tree_marks"]
    assert store.load_overrides(copy)["map_pins"] == edits["map_pins"]
    assert store.load_meta(first) == meta


@pytest.mark.parametrize("reason", ["ShorelineMismatch", "GridAlignmentUnavailable", "TerrainUnconfirmed"])
def test_rejected_binding_saves_only_the_independent_photo(visit, monkeypatch, reason):
    store, _, capture = visit
    store.save_meta("older", {"map_revision": "v1", "planet_name": "island"})
    selected = Mock()
    monkeypatch.setattr(ScanHistory, "settings_for_scan", lambda self, root: (self.settings(), selected))

    def suspect(rt, access, meta, *args, **kwargs):
        meta.update(game_cache=dict(uid="x", scene=2, map_id=7), world_grid={"width": 100})
        return selected, SimpleNamespace(layers={})

    def fail(*a, source, **kw):
        source.metadata.update(scan_alignment={"untrusted": True}, tile_px=99)
        raise action.ScanRegistrationError(reason)

    monkeypatch.setattr(action, "_probe_game_cache_world", suspect)
    monkeypatch.setattr(action, "_assemble_island_scan", fail)
    item = capture()
    assert item.succeeded and item.reason == "visual_ready"
    meta = store.load_meta(item.island_id)
    assert meta["map_source"] == "visual" and meta["terrain_reason"] == reason
    assert "game_cache" not in meta and "scan_alignment" not in meta and "world_grid" not in meta
    assert store.load_meta("older")["map_revision"] == "v1"
    assert store.load_grid(item.island_id) is None


def test_visual_map_refuses_injected_grid_even_if_it_looks_navigable(tmp_path):
    store = IslandCacheStore(tmp_path / "islands")
    store.save_meta("visual", {"map_source": "visual", "map_revision": "sample", "has_terrain": True})
    store.save_pano("visual", np.ones((80, 80, 3), np.uint8))
    store.load_grid = Mock(side_effect=AssertionError("do not load a sidecar grid for a visual scan"))
    with pytest.raises(NavPlanError, match="VisualOnly"):
        IslandRouteMap.load(store, "visual")
