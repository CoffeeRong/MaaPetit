"""Registration, publication and marker invariants when changing capture modes."""
from copy import deepcopy
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action import island_map as action
from maapetit.agent.navigation.flat_map import ChunkGrid
from maapetit.agent.navigation.island_cache import IslandCacheStore, default_overrides
from maapetit.agent.navigation.jump_edges import HeightTerrain
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.map_panorama import StitchedPanorama
from maapetit.agent.navigation.scan_alignment import ScanAlignment
from maapetit.agent.navigation.scan_registration import ScanRegistrationError


def _tree(unit):
    return TreeObject("oak", 12.5 * unit, 11.5 * unit, 12.5 * unit, 14.5 * unit, "plain", False, .95,
                      1., (12 * unit, 11 * unit, unit, unit), trunk=(12.5 * unit, 13.5 * unit))


def _camera(tmp_path, monkeypatch, cell=16, cells=48):
    store = IslandCacheStore(tmp_path / "islands")
    grid = dict(width=cells, height=cells, gx_min=-16, gz_min=32, meters_per_cell=.6, origin_gx=7, origin_gz=13)
    world = SimpleNamespace(grid=SimpleNamespace(**grid), nav=SimpleNamespace(height=np.ones((cells, cells))),
                            layers={"Beach": SimpleNamespace(mask=np.zeros((cells, cells), bool))})
    cache = dict(uid="a", scene=2, map_id=3, snapshot="f" * 24, snapshot_version=2)
    size = (cell * cells,) * 2
    # Saved HD pixels already follow world coordinates. Applying this camera
    # translation again would move every pin, approach and blocked rectangle.
    alignment = ScanAlignment(np.array([[1., 0., -6.], [0., 1., 3.]]), size, size, .91, cell)
    meta = dict(planet_name="home", map_revision="original", stitch_mode="planar_grid", tile_px=cell,
                terrain_evidence={"confirmed": True},
                scan_alignment={**alignment.describe(), "beach_coverage": 1.}, game_cache=cache, world_grid=grid)
    rng = np.random.default_rng(cell)
    pattern = rng.integers(32, 225, (3 * cells, 3 * cells, 3), dtype=np.uint8)
    store.save_pano("home", cv2.resize(pattern, size))
    store.save_meta("home", meta)
    store.save_calibration("home", dict(v_walk_px_s=5.*cell, calibrated=True, self_player_name="Maple",
                                        deg_per_mouse_px=.1, dpp_source="measured"))
    store.save_objects("home", MapObjectResult(trees=[_tree(cell)]))
    pins = [dict(x=(i+.5)*cell, y=(cells-i-.5)*cell, name=f"p{i}") for i in (0, 7, cells//2, cells-1)]
    store.save_overrides("home", {**default_overrides(), "map_pins": pins, "nav_blocks": [[cell, 0, cell, cell]]})
    current = dict(stitch_mode="flat_wasd_rows", game_cache=deepcopy(cache), world_grid=deepcopy(grid), scale=1.)
    unit = action.RECT_CELL_PX
    lines = tuple(float(i * cell) for i in range(0, cells+1, 16))
    chunks = dict(ChunkGrid(lines, lines, lines[1], lines[1]).to_dict(), world_score=.88)
    flat = cv2.resize(pattern, (unit * cells,) * 2)

    def attach(_, grid, *args, **kwargs):
        grid.terrain = HeightTerrain(world.nav.height, .6)
        return True

    monkeypatch.setattr(action, "_rectify_pano_by_chunk_grid", lambda *a, **kw: (flat, None, chunks))
    monkeypatch.setattr(action, "filter_objects_by_nav_world", lambda objects, *a, **kw: objects)
    monkeypatch.setattr(action, "terrain_evidence", lambda *args: {"confirmed": True})
    monkeypatch.setattr(action, "attach_terrain", attach)
    detector = SimpleNamespace(detect=lambda *a, **kw: MapObjectResult(trees=[_tree(unit)]))

    def assemble():
        return action._assemble_island_scan(
            SimpleNamespace(log=lambda *a: None), store=store, island_id="home",
            source=StitchedPanorama(pattern, deepcopy(current), None), detector=detector, resolution_px=6,
            cache_world=world, chosen_cache=object(), rect_cfg=action.RectifyConfig(), h_rect=np.eye(3),
            preserve=True,
        )

    return store, assemble, current, flat


@pytest.mark.parametrize("cell", [4, 8, 12, 16])
def test_flat_after_camera_is_a_separate_world_aligned_copy(tmp_path, monkeypatch, cell):
    store, assemble, current, flat = _camera(tmp_path, monkeypatch, cell)
    original = {f.name: f.read_bytes() for f in store.island_dir("home").iterdir()}
    old_pins = store.load_overrides("home")["map_pins"]
    scan = assemble()
    assert scan.review and scan.review.lost == 0 and scan.review.preview is None
    assert scan.meta["align_shift_xy"] == [0., 0.] and "scan_alignment" not in scan.meta
    assert "grid_check" in scan.meta and scan.can_publish_review()
    result = action._save_review_copy(
        SimpleNamespace(log=lambda _: None), store, "home", "home", flat[:120, :160], scan,
        history=SimpleNamespace(), ticket="", progress=SimpleNamespace(stage=lambda _: None, ready=lambda *a: None),
        diagnostics=None,
    )
    assert result.succeeded and result.island_id != "home"
    assert original == {f.name: f.read_bytes() for f in store.island_dir("home").iterdir()}
    edits = store.load_overrides(result.island_id)
    unit = action.RECT_CELL_PX
    assert edits["nav_blocks"] == [[unit, 0, unit, unit]]
    for old, new in zip(old_pins, edits["map_pins"], strict=True):
        assert old["name"] == new["name"]
        assert (new["x"]/unit, new["y"]/unit) == (old["x"]/cell, old["y"]/cell)
    assert store.load_grid(result.island_id).terrain is not None
    calibration = store.load_calibration(result.island_id)
    assert calibration["self_player_name"] == "Maple"
    assert calibration["v_walk_px_s"] == 5. * unit and calibration["deg_per_mouse_px"] == .1
    assert calibration["meters_per_pixel"] == pytest.approx(.6 / unit)
    assert store.resolve_import_id("home", current) == result.island_id
    assert store.resolve_import_id("home", dict(current, stitch_mode="planar_grid")) == "home"
    tree, = store.load_objects(result.island_id).trees
    assert tree.id == "oak" and tree.trunk == (12.5 * unit, 13.5 * unit)


@pytest.mark.parametrize("field,value", [
    ("uid", "b"), ("scene", 3), ("map_id", 4), ("snapshot", "e"*24), ("snapshot_version", 1),
    ("snapshot", None), ("origin_gx", 8), ("origin_gz", None), ("gx_min", -15), ("gz_min", 31),
    ("meters_per_cell", .5), ("width", 49), ("height", 49),
])
def test_same_shape_cannot_transfer_marks_across_unverified_worlds(tmp_path, monkeypatch, field, value):
    store, assemble, current, _ = _camera(tmp_path, monkeypatch)
    original = store.load_overrides("home")
    key = "game_cache" if field in current["game_cache"] else "world_grid"
    current[key][field] = value
    with pytest.raises(ScanRegistrationError, match="WorldGridChanged|GridAlignmentUnavailable"):
        assemble()
    assert store.load_overrides("home") == original
    assert list(store.root.iterdir()) == [store.island_dir("home")]


def test_distributed_grid_disagreement_vetoes_a_mode_copy(tmp_path, monkeypatch):
    store, assemble, _, flat = _camera(tmp_path, monkeypatch, cells=96)
    flat[:] = np.roll(flat, 4 * action.RECT_CELL_PX, axis=1)
    with pytest.raises(ScanRegistrationError, match="GridAlignmentConflict"):
        assemble()
    assert store.load_meta("home")["map_revision"] == "original"


@pytest.mark.parametrize("proof", [None, {}, {"confirmed": False}, {"confirmed": 1}])
@pytest.mark.parametrize("mode", ["planar_grid", "flat_wasd_rows"])
def test_unverified_fusions_keep_their_original_slots_and_marks(tmp_path, monkeypatch, proof, mode):
    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    old = store.load_meta("home")
    old["terrain_evidence"] = proof
    store.save_meta("home", old)
    edits = store.load_overrides("home")
    incoming.update(stitch_mode=mode)
    thumb = store.load_pano("home")
    assert action.match_existing_island_id(store.root, "home", thumb) is None
    assert store.resolve_import_id("home", incoming) != "home"
    assert store.load_overrides("home") == edits


@pytest.mark.parametrize("mode", ["planar_grid", "flat_wasd_rows"])
def test_a_new_snapshot_gets_its_own_stable_target_even_when_scene_and_thumbnail_repeat(tmp_path, monkeypatch, mode):
    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    incoming.update(stitch_mode=mode)
    seen = {"home"}
    for char in "0123":
        incoming["game_cache"]["snapshot"] = char * 24
        target = store.resolve_import_id("home", incoming)
        assert target not in seen
        seen.add(target)
        store.save_meta(target, dict(incoming, terrain_evidence={"confirmed": True}))
        assert store.resolve_import_id("home", incoming) == target
    assert store.load_meta("home")["map_revision"] == "original"


def test_unbound_external_flat_import_cannot_overwrite_registered_hd(tmp_path, monkeypatch):
    store, _, _, _ = _camera(tmp_path, monkeypatch)
    assert store.resolve_import_id("home", dict(map_source="flat")) != "home"


@pytest.mark.parametrize("field,value", [
    ("snapshot_version", 3), ("snapshot_version", 2.0), ("snapshot", None),
    ("snapshot", "xyz"), ("uid", ""), ("scene", False),
])
def test_damaged_identity_reserves_the_old_slot_even_on_same_mode(tmp_path, monkeypatch, field, value):
    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    existing = store.load_meta("home")
    incoming["stitch_mode"] = existing["stitch_mode"]
    existing["game_cache"][field] = value
    store.save_meta("home", existing)
    target = store.resolve_import_id("home", incoming)
    assert target != "home"
    store.save_meta(target, dict(incoming, terrain_evidence={"confirmed": True}))
    assert store.resolve_import_id("home", incoming) == target


@pytest.mark.parametrize("conflict", ["foreign", "unreadable", "review", "external"])
def test_derived_import_name_is_never_proof_of_identity(tmp_path, monkeypatch, conflict):
    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    incoming["game_cache"]["snapshot"] = "b" * 24
    first = store.resolve_import_id("home", incoming)
    other = deepcopy(incoming)
    if conflict == "foreign":
        other["game_cache"]["snapshot"] = "c" * 24
    elif conflict == "review":
        other["tree_review_of"] = "another"
    elif conflict == "external":
        other.pop("stitch_mode")
        other["map_source"] = "flat_cache"
    store.save_meta(first, other)
    if conflict == "unreadable":
        (store.island_dir(first) / "pano_meta.json").write_bytes(b"{")
    target = store.resolve_import_id("home", incoming)
    assert target not in ("home", first)
    store.save_meta(target, dict(incoming, terrain_evidence={"confirmed": True}))
    assert store.resolve_import_id("home", incoming) == target


@pytest.mark.parametrize("mode", ["flat_wasd_rows", "planar_grid"])
def test_recheck_target_before_decoding_or_detection_even_on_same_mode(tmp_path, monkeypatch, mode):
    store, assemble, incoming, _ = _camera(tmp_path, monkeypatch)
    incoming.update(stitch_mode=mode)
    meta = store.load_meta("home")
    meta.update(stitch_mode=mode)
    store.save_meta("home", meta)
    incoming["game_cache"]["snapshot"] = "b" * 24
    monkeypatch.setattr(action, "_clean_residual_player", lambda *a, **kw: pytest.fail("unbound scan"))
    with pytest.raises(ScanRegistrationError, match="WorldGridChanged"):
        assemble()


@pytest.mark.parametrize("field,value", [
    ("meters_per_cell", False), ("meters_per_cell", 0.), ("origin_gx", float("inf")),
    ("origin_gz", None), ("gx_min", True), ("gz_min", 1.1), ("width", -1), ("height", "48"),
])
def test_equal_but_invalid_grid_metadata_cannot_certify_a_switch(tmp_path, monkeypatch, field, value):
    from maapetit.agent.navigation.scan_identity import same_world

    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    old = store.load_meta("home")
    assert same_world(old, incoming)
    old["world_grid"][field] = incoming["world_grid"][field] = value
    assert not same_world(old, incoming)


def test_repeat_scan_of_a_verified_sibling_keeps_its_own_edits(tmp_path, monkeypatch):
    store, _, incoming, _ = _camera(tmp_path, monkeypatch)
    sibling = store.mode_copy_id("home", incoming)
    other = dict(deepcopy(incoming), tree_review_of="stranger", terrain_evidence={"confirmed": True})
    store.save_meta(sibling, other)
    safe = store.mode_copy_id("home", incoming)
    assert safe not in ("home", sibling)
    store.save_meta(safe, dict(incoming, tree_review_of="home", terrain_evidence={"confirmed": True}))
    assert store.resolve_import_id("home", incoming) == safe
    # A manual history action already names the verified sibling explicitly.
    assert store.resolve_import_id(safe, incoming) == safe
    assert store.load_meta(sibling) == other


@pytest.mark.parametrize("problem", ["missing", "singular", "outside", "coverage"])
def test_a_verified_flat_grid_does_not_repair_invalid_source_geometry(tmp_path, monkeypatch, problem):
    store, assemble, _, _ = _camera(tmp_path, monkeypatch)
    meta = store.load_meta("home")
    if problem == "missing":
        (store.island_dir("home") / "pano_rect.png").unlink()
    elif problem == "outside":
        store.save_overrides("home", {**default_overrides(), "map_pins": [dict(x=1000, y=2, name="outside")]})
    elif problem == "coverage":
        meta["scan_alignment"]["beach_coverage"] = .6
    else:
        meta["scan_alignment"]["to_map"][0][:2] = [0., 0.]
    store.save_meta("home", meta)
    with pytest.raises(ScanRegistrationError, match="MissingSourceMap|MarkerOutsideMap|InvalidScanAlignment"):
        assemble()
