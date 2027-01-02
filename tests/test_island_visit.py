"""Visiting an island cannot transfer ownership from a cache or a previous scan."""
from contextlib import nullcontext
import json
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
@pytest.mark.parametrize("column", [None, 7])
def test_stitch_fault_survives_close_without_following_the_next_scan(visit, mode, column, monkeypatch):
    from maapetit.agent.action import _flat_wasd
    from maapetit.agent.navigation.stitch import StitchConflict

    store, _, capture = visit

    def fail(*a, **kw):
        conflict = StitchConflict("private archive path", at=(3, column))
        if "progress" in kw:
            kw["progress"].conflict(conflict)
        else:
            kw["on_conflict"](conflict)
        return False

    state = store.root.parent / "runtime/minimap_state.json"
    with monkeypatch.context() as patch:
        patch.setattr(action, "_sweep_2d_rectified", fail)
        patch.setattr(_flat_wasd, "stitch_wasd", fail)
        assert not capture(mode).succeeded
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert payload["phase"] == "failed" and not payload["active"]
    assert payload["scan"]["reason"] == ("ScanTurnConflict" if column is None else "ScanTileConflict")
    assert payload["scan"]["row"] == 3 and payload["scan"].get("column") == column
    assert "private archive" not in str(payload)
    assert capture("visual").succeeded
    clean = json.loads(state.read_text(encoding="utf-8"))["scan"]
    assert clean["id"] != payload["scan"]["id"] and "row" not in clean and not clean.get("reason")


def test_spherical_camera_fallback_is_also_independent_without_a_choice(visit, monkeypatch):
    store, _, capture = visit
    sweep = action._sweep_2d_rectified

    def sphere(cache, *args, **kwargs):
        ok = sweep(cache, *args, **kwargs)
        cache.meta.update(stitch_mode="rigid_3dof", unwarp=dict(model="spherical_pinhole_v2"))
        return ok

    monkeypatch.setattr(action, "_sweep_2d_rectified", sphere)
    result = capture()
    assert result.succeeded and result.reason == "visual_ready"
    assert store.load_grid(result.island_id) is None


@pytest.mark.parametrize("mode", ["visual", "pano", "flat_scan"])
def test_standalone_captures_skip_player_search_and_personal_calibration(visit, mode, monkeypatch):
    _, _, capture = visit
    search = Mock(return_value=None)
    monkeypatch.setattr(action, "locate_player_on_pano_detailed", search)
    assert capture(mode).succeeded
    search.assert_not_called()


@pytest.mark.parametrize("mode", ["planar_grid", "flat_wasd_rows"])
def test_perfect_outer_match_with_no_inland_evidence_stops_before_detection(tmp_path, mode, monkeypatch):
    from maapetit.agent.navigation.map_panorama import StitchedPanorama
    from maapetit.agent.navigation.scan_alignment import ScanAlignment

    unit, cells = action.RECT_CELL_PX, 32
    shape = (unit * cells, unit * cells)
    image = np.full((*shape, 3), 130, np.uint8)
    shore = np.zeros((cells, cells), bool)
    shore[2:-2, 2:-2] = True
    shore[4:-4, 4:-4] = False
    world = SimpleNamespace(grid=SimpleNamespace(width=cells, height=cells),
                            nav=SimpleNamespace(height=np.ones_like(shore, np.float32)),
                            layers={"Beach": SimpleNamespace(mask=shore)})
    alignment = ScanAlignment(np.eye(3)[:2], shape, shape, .99, unit)
    monkeypatch.setattr(ScanAlignment, "fit", lambda *a, **kw: alignment)
    monkeypatch.setattr(action, "_rectify_pano_by_chunk_grid", lambda *a, **kw: (image, None, {"world_score": .99}))
    forbidden = Mock(side_effect=AssertionError("candidate was never verified"))
    detector = SimpleNamespace(detect=forbidden)
    monkeypatch.setattr(action, "build_weighted_grid_from_panorama", forbidden)
    source = StitchedPanorama(image, dict(stitch_mode=mode, scale=1., zoom="max", already_cropped_valid=True), None)
    with pytest.raises(action.ScanRegistrationError, match="TerrainUnconfirmed"):
        action._assemble_island_scan(
            Mock(), store=IslandCacheStore(tmp_path / "islands"), island_id="photo", source=source,
            detector=detector, resolution_px=unit, cache_world=world, chosen_cache=object(),
            rect_cfg=action.RectifyConfig(), h_rect=np.eye(3), preserve=False,
        )
    forbidden.assert_not_called()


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


def test_visual_history_reuses_published_pixels_and_rejects_a_torn_source(visit):
    store, _, capture = visit
    item = capture("visual")
    history = ScanHistory(store.root)
    key = history.catalog()["scans"][0]["id"]
    photo, _, island, _ = history.restore(key)
    assert island == item.island_id
    np.testing.assert_array_equal(photo.image, store.load_pano(island))
    assert not list((store.root.parent / "scan-history").glob("*-source.png"))
    store.save_pano(island, np.roll(photo.image, 2, axis=1))
    with pytest.raises(ValueError, match="InvalidScan"):
        history.restore(key)


@pytest.mark.parametrize("mode", ["planar_grid", "flat_wasd_rows"])
def test_repeat_detection_keeps_visibility_and_the_same_optical_plane(tmp_path, mode, monkeypatch):
    from maapetit.agent.action._island_photo import save_photo
    from maapetit.agent.navigation.map_panorama import StitchedPanorama

    image = np.random.default_rng(44).integers(50, 240, (110, 480, 3), np.uint8)
    visible = np.ones(image.shape[:2], np.uint8)
    visible[-22:, :116] = 0  # UI pixels can be bright. They still are not observations.
    source = StitchedPanorama(image, {"stitch_mode": mode}, visible)
    store = IslandCacheStore(tmp_path / "islands")
    detector = Mock()
    detector.detect.return_value = MapObjectResult()
    meta, _ = save_photo(store, source, image, "sample", detector, Mock())
    island = meta["island_id"]
    monkeypatch.setattr("maapetit.agent.navigation.tree_review.ClassicalVoxelObjectDetector", lambda: detector)
    for _ in range(2):
        np.testing.assert_array_equal(image, store.load_pano(island))
        result = redetect_saved_trees(store, island, map_revision(store.load_meta(island)), 0)
        island = result["island"]
    for call in detector.detect.call_args_list:
        options = call.kwargs["meta"]
        assert options["planar_grid"]
        np.testing.assert_array_equal(options["valid_mask"], visible)


@pytest.mark.parametrize("pitch", [13.95, 14.05, 14.25, 15.75])
def test_detection_keeps_fractional_sampling_across_the_downsample_boundary(tmp_path, pitch, monkeypatch):
    from maapetit.agent.action._island_photo import save_photo
    from maapetit.agent.navigation.game_cache import WorldGrid
    from maapetit.agent.navigation.map_panorama import StitchedPanorama

    width = round(pitch * WorldGrid().width)
    image = np.random.default_rng(80).integers(55, 180, (80, width, 3), np.uint8)
    source = StitchedPanorama(image, {"stitch_mode": "planar_grid"}, None)
    detector = Mock()
    detector.detect.return_value = MapObjectResult()
    store = IslandCacheStore(tmp_path / "islands")
    meta, _ = save_photo(store, source, image, "sample", detector, Mock())
    monkeypatch.setattr("maapetit.agent.navigation.tree_review.ClassicalVoxelObjectDetector", lambda: detector)
    redetect_saved_trees(store, meta["island_id"], map_revision(meta), 0)
    assert len(detector.detect.call_args_list) == 2
    for call in detector.detect.call_args_list:
        assert call.kwargs["meta"]["tile_px"] == pytest.approx(width / WorldGrid().width)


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
    state = json.loads((store.root.parent / "runtime/minimap_state.json").read_text(encoding="utf-8"))
    assert state["phase"] == "ready" and state["scan"]["mode"] == "visual"
    assert state["scan"]["reason"] == reason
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


@pytest.mark.parametrize("mode", ["visual", "flat_scan", "flat"])
def test_explicit_photo_ignores_a_saved_cache_from_another_account(visit, mode, monkeypatch):
    from maapetit.agent.navigation.scan_history import ScanSettings

    store, _, capture = visit
    CacheAccess(store.root).decide("allowed")
    monkeypatch.setattr(ScanHistory, "settings", lambda self: ScanSettings(snapshot="c"*24))
    spy = Mock(side_effect=AssertionError("cross-account cache read"))
    monkeypatch.setattr(CacheAccess, "discover", spy)
    result = capture(mode)
    assert result.succeeded and result.reason == "visual_ready"
    spy.assert_not_called()


@pytest.mark.parametrize("mode", ["pano", "flat_cache", "game_cache"])
def test_known_expired_binding_stops_before_capture_and_explicit_photo_still_works(visit, monkeypatch, mode):
    from maapetit.agent.navigation.scan_history import ScanSettings

    store, _, capture = visit
    CacheAccess(store.root).decide("allowed")
    monkeypatch.setattr(ScanHistory, "settings", lambda self: ScanSettings(snapshot="a"*24))
    spy = Mock(return_value=[])
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", spy)
    with monkeypatch.context() as guard:
        guard.setattr(action, "_scan_views", Mock(side_effect=AssertionError("stale scan started")))
        result = capture(mode)
        assert not result.succeeded and result.reason == "SnapshotChanged"
    assert capture("visual").reason == "visual_ready"
    spy.assert_called_once()


def test_revoking_access_never_blocks_a_photo_or_falls_back_to_another_cache(visit, monkeypatch):
    from maapetit.agent.navigation.scan_history import ScanSettings

    store, _, capture = visit
    CacheAccess(store.root).decide("denied")
    monkeypatch.setattr(ScanHistory, "settings", lambda self: ScanSettings(snapshot="a"*24))
    spy = Mock(return_value=[])
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", spy)
    result = capture()
    assert result.succeeded and result.reason == "visual_ready"
    spy.assert_not_called()
    assert store.load_meta(result.island_id)["terrain_reason"] == "CacheAccessRequired"
