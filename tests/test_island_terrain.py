"""Cache-only maps are independent planning artifacts. No game or controller is needed."""
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.action.island_map import run_island_map_init
from maapetit.agent.action.island_workspace import handle
from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.game_cache import (
    BtidLayerMask, GameCacheSet, GameCacheWorld, NavGrid, WorldGrid,
)
from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.scan_history import ScanHistory, fingerprint
from maapetit.agent.next.l4.island_route import IslandRouteMap, preview_route


def _fixture(root: Path, number: int) -> GameCacheSet:
    nav = root / f"{number}.nav"
    layer = root / f"{number}.layer"
    nav.write_bytes(b"mesh")
    layer.write_bytes(b"mask")
    return GameCacheSet(root, "test", 2, number, nav, {"OpenArea": layer})


def _world() -> GameCacheWorld:
    shape = (32, 48)
    height = np.zeros(shape, np.float32)
    height[5, 6] = np.nan
    coverage = np.ones(shape, np.float32)
    coverage[6, 7] = 0.1
    fish = np.zeros(shape, bool)
    fish[7, 8] = True
    nav = NavGrid(height, np.ones(shape, np.uint16), coverage)
    layers = {"OpenArea": BtidLayerMask("OpenArea", (), ~fish), "Fishing": BtidLayerMask("Fishing", (), fish)}
    return GameCacheWorld(WorldGrid(width=48, height=32), None, "test", (), nav, layers)


@pytest.fixture
def cache(tmp_path: Path, monkeypatch):
    source = _fixture(tmp_path, 27)
    discover = Mock(return_value=[source])
    read = Mock(return_value=_world())
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", discover)
    monkeypatch.setattr(GameCacheSet, "to_world_grid", read)
    return tmp_path / "islands", source, discover, read


def test_repairing_a_corrupt_preset_needs_an_explicit_save_without_a_binding(cache):
    from maapetit.agent.file_io import write_json

    root, source, discover, read = cache
    path = root.parent / "runtime" / "scan-settings.json"
    stamp = fingerprint(source)
    write_json(path, {"preset": "custom", "snapshot": stamp, "horizontal": 155})
    catalog = handle(root, {"action": "list"})
    assert catalog["settings"]["snapshot"] == ""
    with pytest.raises(ValueError, match="InvalidScan"):
        handle(root, {"action": "save", "snapshot": stamp, "expectedSnapshot": ""})
    with pytest.raises(ValueError, match="InvalidScan"):
        ScanHistory(root).settings_for_scan(None)
    new = {**catalog["settings"], "preset": "dense"}
    result = handle(root, {"action": "save", "settings": new, "expectedSnapshot": ""})
    assert result["settings"]["preset"] == "dense"
    assert ScanHistory(root).settings_for_scan(None)[1] is None
    discover.assert_not_called()
    read.assert_not_called()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("change", ["none", "rewrite", "replace", "revoke", "another_editor"])
def test_explicit_task_binding_is_independent_of_preview_order_and_scan_defaults(cache, reverse, change):
    from dataclasses import replace

    root, source, discover, read = cache
    other = replace(source, uid="separate-local-account")
    discover.return_value = [source, other] if reverse else [other, source]
    access = CacheAccess(root)
    access.decide("allowed")
    history = ScanHistory(root)
    first, second = fingerprint(source), fingerprint(other)
    handle(root, {"action": "save", "settings": {"preset": "dense", "adaptive": False}})
    before = history.settings()
    preview = handle(root, {"action": "terrain", "id": first})
    assert preview["island"] == "terrain_" + first and not history.settings().snapshot
    discover.return_value.reverse()
    read.reset_mock()
    request = {"action": "save", "snapshot": second, "expectedSnapshot": ""}
    if change == "revoke":
        access.decide("denied")
    elif change == "rewrite":
        other.btid_paths["OpenArea"].write_bytes(b"other")
    elif change == "replace":
        discover.return_value = [source]
    elif change == "another_editor":
        history.save(replace(before, snapshot=first))
    if change != "none":
        with pytest.raises(ValueError, match="SnapshotChanged|CacheAccessRequired"):
            handle(root, request)
        assert history.settings() == (replace(before, snapshot=first) if change == "another_editor" else before)
    else:
        result = handle(root, request)
        assert result["settings"]["snapshot"] == second
        assert history.settings() == replace(before, snapshot=second)
        assert history.settings_for_scan(None)[1].cache.uid == other.uid
        discover.return_value = [source]
        with pytest.raises(ValueError, match="SnapshotChanged"):
            history.settings_for_scan(None)
        handle(root, {"action": "save", "snapshot": "", "expectedSnapshot": second})
        assert history.settings() == before
    read.assert_not_called()


@pytest.mark.parametrize("value", [None, 1, "b", True, ["stale"]])
def test_an_invalid_task_binding_cannot_clear_the_saved_setting(cache, value):
    root, source, _, _ = cache
    CacheAccess(root).decide("allowed")
    stamp = fingerprint(source)
    handle(root, {"action": "save", "settings": {"snapshot": stamp}})
    with pytest.raises(ValueError, match="SnapshotChanged|InvalidScan"):
        handle(root, {"action": "save", "snapshot": value, "expectedSnapshot": stamp})
    assert ScanHistory(root).settings().snapshot == stamp


@pytest.mark.parametrize("chosen", ["none", "same", "other"])
def test_preview_reports_the_saved_task_selection_after_materialization(cache, chosen):
    from dataclasses import replace

    root, source, discover, _ = cache
    other = replace(source, uid="another")
    discover.return_value = [source, other]
    CacheAccess(root).decide("allowed")
    key = fingerprint(source)
    binding = {"none": "", "same": key, "other": fingerprint(other)}[chosen]
    handle(root, {"action": "save", "settings": {"snapshot": binding}})
    for _ in range(2):
        result = handle(root, {"action": "terrain", "id": key})
        assert result["taskBound"] is (chosen == "same")
        assert ScanHistory(root).settings().snapshot == binding
        assert "uid" not in result and "snapshot" not in result


def test_requires_consent_and_an_explicit_current_snapshot(cache):
    root, source, discover, read = cache
    request = {"action": "terrain", "id": fingerprint(source)}
    access = CacheAccess(root)
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        handle(root, request)
    discover.assert_not_called()
    access.decide("allowed")
    discover.return_value.append(_fixture(root.parent, 28))
    result = run_island_map_init(Mock(), cache_root=root, map_source="game_cache")
    assert not result.succeeded and result.reason == "ChooseSnapshot"
    with pytest.raises(ValueError, match="ChooseSnapshot"):
        handle(root, {"action": "terrain"})
    with pytest.raises(ValueError, match="SnapshotChanged"):
        handle(root, {"action": "terrain", "id": "../" * 8})
    source.btid_paths["OpenArea"].write_bytes(b"changed")
    with pytest.raises(ValueError, match="SnapshotChanged"):
        handle(root, request)
    read.assert_not_called()
    assert not list(root.glob("*/pano_meta.json"))


def test_rewritten_single_cache_is_still_only_a_preview_candidate(cache):
    """A visit may rewrite the only navmesh without supplying another island's layers."""
    root, source, discover, _ = cache
    CacheAccess(root).decide("allowed")
    history = ScanHistory(root)
    first = fingerprint(source)
    # A different map number with no terrain and a full set from another scene
    # must not become island candidates merely because the first file changed.
    discover.return_value.extend([
        GameCacheSet(source.root, source.uid, 2, 28, source.nav_path, {}),
        GameCacheSet(source.root, source.uid, 3, 29, source.nav_path, source.btid_paths),
    ])
    source.nav_path.write_bytes(b"updated mesh")
    only, = history.catalog()["snapshots"]
    assert only["id"] != first and only["map"] == source.map_id
    assert "planet_name" not in only
    _, selected = history.settings_for_scan(None)
    assert selected is None
    result = run_island_map_init(Mock(), cache_root=root, map_source="game_cache")
    assert not result.succeeded and result.reason == "ChooseSnapshot"
    with pytest.raises(ValueError, match="SnapshotChanged"):
        handle(root, {"action": "terrain", "id": first})
    uid = handle(root, {"action": "terrain", "id": only["id"]})["island"]
    assert not IslandRouteMap.load(IslandCacheStore(root), uid).grid.metadata.supports_map_ui


def test_native_grid_is_preview_only_and_repeat_build_keeps_marks(cache):
    root, source, _, read = cache
    CacheAccess(root).decide("allowed")
    store = IslandCacheStore(root)
    store.save_meta("photo", {"map_source": "pano", "map_revision": "v1"})
    uid = handle(root, {"action": "terrain", "id": fingerprint(source)})["island"]
    read.assert_called_once_with(samples=4)
    path = store.island_dir(uid)
    assert (path / "cache_terrain.png").is_file()
    assert not (path / "pano_rect.png").exists()
    assert not store.load_objects(uid).trees
    assert store.list_island_ids() == ["photo"]
    island = IslandRouteMap.load(store, uid)
    assert not island.grid.metadata.supports_map_ui
    assert island.terrain.shape == (32, 48)
    assert np.isfinite(island.terrain.cost).sum() == 32 * 48 - 3
    assert not np.isfinite(island.terrain.cost[[5, 6, 7], [6, 7, 8]]).any()
    original = store.load_meta(uid)
    request = dict(island_id=uid, map_revision=original["map_revision"], overrides_revision=island.edits,
                   start={"x": 168, "y": 168}, goals=[{"x": 328, "y": 168}])
    assert preview_route(store, request)["meters"] == pytest.approx(10 * WorldGrid().meters_per_cell)
    store.save_overrides(uid, {"revision": 7, "map_pins": [{"x": 88, "y": 72, "name": "keep"}]})
    runtime = Mock()
    handle(root, {"action": "save", "settings": {"snapshot": fingerprint(source)}})
    result = run_island_map_init(runtime, cache_root=root, map_source="game_cache")
    assert result.succeeded and result.island_id == uid
    assert store.load_overrides(uid)["map_pins"][0]["name"] == "keep"
    assert store.load_meta(uid) == original
    read.assert_called_once()
    assert {call[0] for call in runtime.method_calls} == {"log"}
    store.save_meta(uid, original | {"game_cache": {"snapshot": "different"}})
    with pytest.raises(ValueError, match="MapChanged"):
        handle(root, {"action": "terrain", "id": fingerprint(source)})
    store.save_meta(uid, original)
    CacheAccess(root).decide("denied")
    assert preview_route(store, request | {"overrides_revision": 7})["meters"] > 0
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        handle(root, {"action": "terrain", "id": fingerprint(source)})


@pytest.mark.parametrize("reason", ["CacheAccessRequired", "SnapshotChanged", "TerrainUnavailable"])
def test_changed_or_incomplete_input_never_publishes(cache, reason):
    root, source, _, read = cache
    access = CacheAccess(root)
    access.decide("allowed")

    def change(**kwargs):
        world = _world()
        if reason == "CacheAccessRequired":
            access.decide("denied")
        elif reason == "SnapshotChanged":
            source.btid_paths["OpenArea"].write_bytes(b"new snapshot")
        else:
            world.layers.clear()
        return world

    read.side_effect = change
    with pytest.raises(ValueError, match=reason):
        handle(root, {"action": "terrain", "id": fingerprint(source)})
    assert not list(root.glob("terrain_*"))


def test_changing_islands_keeps_distinct_dimensions_and_barriers(cache):
    root, source, discover, read = cache
    second = _fixture(root.parent, 91)
    discover.return_value.append(second)
    CacheAccess(root).decide("allowed")
    first = handle(root, {"action": "terrain", "id": fingerprint(source)})["island"]
    shape = (64, 32)
    barrier = np.zeros(shape, bool)
    barrier[30:35, :] = True
    nav = NavGrid(np.ones(shape, np.float32), np.ones(shape, np.uint16), np.ones(shape, np.float32))
    layers = {"OpenArea": BtidLayerMask("OpenArea", (), ~barrier), "Fishing": BtidLayerMask("Fishing", (), barrier)}
    read.return_value = GameCacheWorld(WorldGrid(width=32, height=64), second.key, "test", (), nav, layers)
    other = handle(root, {"action": "terrain", "id": fingerprint(second)})["island"]
    store = IslandCacheStore(root)
    assert first != other and store.load_grid(first).shape == (32, 48)
    later = store.load_grid(other)
    assert later.shape == shape
    np.testing.assert_array_equal(np.isfinite(later.cost), ~barrier)
    assert store.list_island_ids() == []


@pytest.mark.parametrize('target', ['nav', 'layer'])
def test_replaced_file_even_with_preserved_metadata_invalidates_selection(cache, target):
    import os

    root, source, _, read = cache
    CacheAccess(root).decide('allowed')
    before = fingerprint(source)
    path = source.nav_path if target == 'nav' else source.btid_paths['OpenArea']
    info = path.stat()
    path.write_bytes(b'flip')
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert path.stat().st_size == info.st_size
    assert fingerprint(source) != before
    with pytest.raises(ValueError, match='SnapshotChanged'):
        handle(root, {'action': 'terrain', 'id': before})
    read.assert_not_called()


@pytest.mark.parametrize('change,reason', [
    ('revoke', 'CacheAccessRequired'), ('edit', 'SnapshotChanged'), ('replace', 'SnapshotChanged'),
])
def test_repeat_build_revalidates_its_source_before_reusing_a_map(cache, monkeypatch, change, reason):
    root, source, discover, read = cache
    access = CacheAccess(root)
    access.decide('allowed')
    request = {'action': 'terrain', 'id': fingerprint(source)}
    uid = handle(root, request)['island']
    store = IslandCacheStore(root)
    original = store.load_meta(uid)
    load = IslandCacheStore.load_grid

    def intercepted(self, key):
        result = load(self, key)
        if change == 'revoke':
            access.decide('denied')
        elif change == 'edit':
            source.nav_path.write_bytes(b'edited')
        else:
            discover.return_value = [_fixture(root.parent, 33)]
        return result

    monkeypatch.setattr(IslandCacheStore, 'load_grid', intercepted)
    with pytest.raises(ValueError, match=reason):
        handle(root, request)
    assert store.load_meta(uid) == original
    read.assert_called_once()


@pytest.mark.parametrize('race', ['map', 'edits', 'none'])
def test_single_landing_preview_rechecks_revision_after_route_failure(cache, monkeypatch, race):
    from maapetit.agent.next.l4 import island_route as routes

    root, source, _, _ = cache
    CacheAccess(root).decide('allowed')
    uid = handle(root, {'action': 'terrain', 'id': fingerprint(source)})['island']
    store = IslandCacheStore(root)
    original = store.load_meta(uid)
    request = dict(island_id=uid, map_revision=original['map_revision'], overrides_revision=0,
                   start={'x': 168, 'y': 168}, goals=[{'x': 328, 'y': 168}])

    def fail(*args):
        if race == 'map':
            store.save_meta(uid, original | {'map_revision': 'new'})
        elif race == 'edits':
            store.save_overrides(uid, {'revision': 1})
        raise routes.NavPlanError('NoPath')

    monkeypatch.setattr(routes.RoutePreRehearsalPlanner, 'rehearse', fail)
    if race != 'none':
        with pytest.raises(routes.NavPlanError) as err:
            preview_route(store, request, review=True)
        assert err.value.code == 'MapChanged'
        return
    result = preview_route(store, request, review=True)
    assert result == {'goals': request['goals'], 'routeError': 'NoPath'}
    for review, goals in [(False, 1), (True, 2)]:
        with pytest.raises(routes.NavPlanError) as err:
            preview_route(store, request | {'goals': request['goals'] * goals}, review=review)
        assert err.value.code == 'NoPath'


@pytest.mark.parametrize('source', ['game_cache', 'flat_cache'])
def test_no_implicit_latest_island_even_before_first_input(cache, source):
    root, _, discover, read = cache
    CacheAccess(root).decide('allowed')
    discover.return_value.append(_fixture(root.parent, 29))
    runtime = Mock(stopped=False)
    result = run_island_map_init(runtime, cache_root=root, map_source=source)
    assert not result.succeeded and result.reason == 'ChooseSnapshot'
    read.assert_not_called()
    runtime.capture.assert_not_called()
    runtime.key_down.assert_not_called()


def test_external_flat_fallback_binds_exactly_one_snapshot_before_entering_the_game(cache):
    from contextlib import nullcontext

    root, first, discover, read = cache
    CacheAccess(root).decide('allowed')
    handle(root, {"action": "save", "settings": {"snapshot": fingerprint(first)}})
    discover.reset_mock()
    runtime = Mock(stopped=True)
    session = Mock()
    session.open.return_value = nullcontext(None)
    result = run_island_map_init(runtime, cache_root=root, map_source="flat_cache",
                                 flat_map_dir=root.parent / "missing", map_session=session)
    assert not result.succeeded
    session.open.assert_called_once()
    discover.assert_called_once()
    read.assert_not_called()


@pytest.mark.parametrize("change", ["uid", "snapshot", "world", "revoked"])
def test_incremental_sweep_preflights_binding_before_any_tiles(cache, monkeypatch, change):
    from contextlib import nullcontext
    from maapetit.agent.action import island_map as action

    root, source, _, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    cache_meta = dict(uid=source.uid, scene=source.scene, map_id=source.map_id, snapshot_version=2,
                      snapshot=fingerprint(source))
    handle(root, {"action": "save", "settings": {"snapshot": fingerprint(source)}})
    if change in ("uid", "snapshot"):
        cache_meta[change] = "d" * 24
    if change == "revoked":
        access.decide("denied")
    store = IslandCacheStore(root)
    meta = dict(planet_name="home", game_cache=cache_meta, stitch_mode="planar_grid")
    if change == "world":
        meta["world_grid"] = {"gx_min": -50}
    store.save_meta("home_aabbccdd", meta)
    runtime, session = Mock(stopped=False), Mock()
    frame = np.zeros((720, 1280, 3), np.uint8)
    session.open.return_value = nullcontext(frame)
    monkeypatch.setattr(action, "horizontal_scale_of", lambda *_: 1.)
    monkeypatch.setattr(action, "read_planet_name", lambda *_: "home")
    monkeypatch.setattr(action, "_scan_views", lambda *_: (frame, frame))
    monkeypatch.setattr(action, "match_existing_island_id", lambda *_: "home_aabbccdd")
    monkeypatch.setattr(action, "_sweep_2d_rectified", lambda *a, **kw: pytest.fail("stale sweep"))
    result = action.run_island_map_update(runtime, cache_root=root, map_session=session)
    assert not result.succeeded
    assert result.reason == ("CacheAccessRequired" if change == "revoked" else "island_changed")
    read.assert_not_called()
    assert store.load_meta("home_aabbccdd") == meta


@pytest.mark.parametrize('interrupt', ['encode', 'revoke', 'edit', 'replace'])
def test_incomplete_publication_cannot_overwrite_a_complete_revision(cache, monkeypatch, interrupt):
    from maapetit.agent.navigation import island_cache as storage
    from maapetit.agent.navigation.map_objects import MapObjectResult
    from maapetit.agent.action._island_terrain import _terrain_grid

    root, chosen, _, _ = cache
    access = CacheAccess(root)
    access.decide('allowed')
    source = access.select(None, fingerprint(chosen))
    store = IslandCacheStore(root)
    key = 'snapshot'
    grid = _terrain_grid(Mock(), _world())
    image = np.zeros((72, 128, 3), np.uint8)
    before = dict(planet_name='test')
    objects = MapObjectResult(detector='test')
    store.publish_map(key, image, image, before, grid, objects, {'revision': 0}, None)
    revision = before['map_revision']
    original = store.load_meta(key)
    first = {p.name: p.read_bytes() for p in store.island_dir(key).iterdir() if p.is_file()}
    preview = storage.save_cache_terrain_preview

    def sabotage(folder, terrain):
        if interrupt == 'encode':
            return None
        if interrupt == 'revoke':
            access.decide('denied')
        if interrupt == 'edit':
            store.save_overrides(key, {'revision': 1, 'map_pins': [{'name': 'keep', 'x': 8, 'y': 8}]})
        return preview(folder, terrain)

    monkeypatch.setattr(storage, 'save_cache_terrain_preview', sabotage)
    if interrupt == 'replace':
        replace_file = Path.replace

        def fail_once(path, dest):
            if dest == store.island_dir(key) / 'objects.json':
                monkeypatch.setattr(Path, 'replace', replace_file)
                raise PermissionError('busy')
            return replace_file(path, dest)

        monkeypatch.setattr(Path, 'replace', fail_once)
    with pytest.raises((OSError, ValueError)):
        store.publish_map(key, image + 18, image, {}, grid, objects, {'revision': 0}, None,
                          expected=(revision, 0), verify=source.verify)
    assert store.load_meta(key) == original
    for name, data in first.items():
        if interrupt == 'edit' and name == 'user_overrides.json':
            assert store.load_overrides(key)['revision'] == 1
        else:
            assert (store.island_dir(key) / name).read_bytes() == data


@pytest.mark.parametrize("field,value", [
    ("uid", "another"), ("scene", 1), ("map_id", 99), ("snapshot", "b" * 24),
    ("snapshot_version", 77), ("gx_min", 321), ("gz_min", 127), ("meters_per_cell", .61),
    ("origin_gx", 416.5), ("width", 64),
])
def test_terrain_replay_never_overwrites_a_conflicting_binding(cache, monkeypatch, field, value):
    from copy import deepcopy
    from maapetit.agent.action.island_map import _probe_game_cache_world
    from maapetit.agent.navigation.game_cache_map import world_grid_meta

    root, source, _, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    monkeypatch.setattr(GameCacheSet, "infer_world_grid", lambda self: _world().grid)
    binding = dict(uid=source.uid, scene=source.scene, map_id=source.map_id,
                   snapshot=fingerprint(source), snapshot_version=2)
    grid = world_grid_meta(_world().grid)
    (binding if field in binding else grid)[field] = value
    meta = dict(game_cache=binding, world_grid=grid)
    before = deepcopy(meta)
    assert _probe_game_cache_world(Mock(), access, meta, None, fingerprint(source)) == (None, None)
    assert before == meta
    read.assert_not_called()


def test_replay_requires_original_content_or_explicit_legacy_copy(cache, monkeypatch):
    from maapetit.agent.action.island_map import _probe_game_cache_world

    root, source, _, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    monkeypatch.setattr(GameCacheSet, "infer_world_grid", lambda self: _world().grid)
    meta = dict(game_cache=dict(uid=source.uid, scene=source.scene, map_id=source.map_id, snapshot='old'))
    assert _probe_game_cache_world(Mock(), access, meta, None) == (None, None)
    read.assert_not_called()
    selected, world = _probe_game_cache_world(Mock(), access, meta, None, fingerprint(source))
    assert selected and world and meta["game_cache"]["snapshot_version"] == 2
    assert meta["game_cache"]["snapshot"] == selected.stamp
    selected, _ = _probe_game_cache_world(Mock(), access, meta, None)
    assert selected
    source.nav_path.write_bytes(b"edit")
    assert _probe_game_cache_world(Mock(), access, meta, None) == (None, None)
    assert read.call_count == 2


def test_cache_admission_matrix_includes_hit_rebuild_and_revocation(tmp_path, monkeypatch):
    from itertools import product
    from maapetit.agent.action._island_terrain import build_terrain_map

    for index, (initial, revoke, hit, count, choice, changed) in enumerate(
        product((True, False), (True, False), (True, False), range(3), ("", "valid", "bad"), (True, False))
    ):
        folder = tmp_path / str(index)
        folder.mkdir()
        store = IslandCacheStore(folder / "islands")
        access = CacheAccess(store.root)
        first, other = _fixture(folder, 1), _fixture(folder, 2)
        digest = fingerprint(first)
        selected = digest if choice == "valid" else choice
        discovery = Mock(return_value=[first, other][:count])
        load = IslandCacheStore.load_grid
        trace = []

        def boundary():
            trace.append("check")
            if revoke:
                access.decide("denied")
            if changed:
                first.nav_path.write_bytes(b"edit")

        def fetch(*args, **kwargs):
            boundary()
            return _world()

        def cached(owner, island):
            result = load(owner, island)
            boundary()
            return result

        with monkeypatch.context() as m:
            m.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", discovery)
            m.setattr(IslandCacheStore, "load_grid", cached)
            m.setattr(GameCacheSet, "to_world_grid", fetch)
            if hit:
                m.setattr(GameCacheSet, "to_world_grid", lambda *a, **kw: _world())
                access.decide("allowed")
                discovery.return_value = [first]
                build_terrain_map(Mock(), store, digest)
                discovery.return_value = [first, other][:count]
                discovery.reset_mock()
                m.setattr(GameCacheSet, "to_world_grid", fetch)
            access.decide("allowed" if initial else "denied")
            ready = initial and count > 0 and choice == "valid"
            if ready and not revoke and not changed:
                assert build_terrain_map(Mock(), store, selected) == "terrain_" + digest
            else:
                with pytest.raises(ValueError, match="CacheAccessRequired|ChooseSnapshot|SnapshotChanged|TerrainUnavailable"):
                    build_terrain_map(Mock(), store, selected)
            if not initial:
                discovery.assert_not_called()
            assert bool(trace) == ready
            assert bool(list(store.root.glob("terrain_*"))) == (hit or (ready and not revoke and not changed))


def test_copy_cannot_take_ownership_while_source_writer_holds_lock(tmp_path):
    from maapetit.agent.navigation.island_cache import _map_writer

    store = IslandCacheStore(tmp_path / "islands")
    store.save_meta("old", {"map_revision": "v1"})
    with _map_writer(store.island_dir("old")), pytest.raises(ValueError, match="MapChanged"):
        with store.stage_copy("old", "copy", "v1", 0) as stage:
            stage.save_meta("copy", {"map_revision": "v2"})
    assert not store.island_dir("copy").exists()


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("hit", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_only_explicit_snapshot_can_reach_publication_even_if_candidates_change(cache, hit, explicit, reverse):
    root, source, discover, _ = cache
    CacheAccess(root).decide("allowed")
    from maapetit.agent.action._island_terrain import build_terrain_map

    def build():
        return build_terrain_map(Mock(), IslandCacheStore(root), fingerprint(source) if explicit else "")

    if hit:
        build_terrain_map(Mock(), IslandCacheStore(root), fingerprint(source))
    both = [source, _fixture(root.parent, 91)]
    if reverse:
        both.reverse()
    discover.side_effect = [[source], both]
    if explicit:
        assert build() == "terrain_" + fingerprint(source)
    else:
        with pytest.raises(ValueError, match="ChooseSnapshot"):
            build()
    assert discover.call_count == 2 * (int(explicit) + int(hit))
    assert len(list(root.glob("*/pano_meta.json"))) == int(hit or explicit)


@pytest.mark.parametrize("other", ["grid", "scene", "map_id", "island_id"])
def test_same_sized_foreign_terrain_cannot_become_a_hit(cache, other):
    root, source, _, _ = cache
    CacheAccess(root).decide("allowed")
    store = IslandCacheStore(root)
    request = {"action": "terrain", "id": fingerprint(source)}
    target = handle(root, request)["island"]
    entry = store.load_meta(target)
    if other == "grid":
        grid = store.load_grid(target)
        grid.terrain.height[10, 10] += 0.025
        store.save_grid(target, grid)
    elif other == "island_id":
        store.save_meta(target, entry | {"island_id": "elsewhere"})
    else:
        entry["game_cache"][other] += 1
        store.save_meta(target, entry)
    with pytest.raises(ValueError, match="MapChanged"):
        handle(root, request)
    if other == "grid":
        assert store.load_grid(target) is None
    assert store.island_dir(target).is_dir()


@pytest.mark.parametrize("present", [False, True])
def test_scan_never_upgrades_an_implicit_choice_to_user_confirmation(cache, present):
    from maapetit.agent.action.island_map import _probe_game_cache_world
    from maapetit.agent.navigation.scan_history import ScanHistory

    root, first, discover, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    discover.return_value = [first] if present else []
    settings, selected = ScanHistory(root).settings_for_scan(None)
    assert not settings.snapshot and selected is None
    discover.assert_not_called()
    discover.return_value.append(_fixture(root.parent, 28))
    meta = {}
    assert _probe_game_cache_world(
        Mock(), access, meta, None, fresh_scan=True, selected=selected,
    ) == (None, None)
    assert not meta
    read.assert_not_called()


@pytest.mark.parametrize("change", ["height", "flags", "layer", "account", "auxiliary"])
def test_file_revision_is_not_an_island_and_terrain_is_scoped_to_an_account(cache, change):
    """Identical terrain may arrive in different envelopes after each visit."""
    from dataclasses import replace
    from tests.test_game_cache import build_nvdb, build_tile, poly_bytes

    root, source, discover, read = cache
    CacheAccess(root).decide("allowed")
    store = IslandCacheStore(root)

    def write_mesh(version, mutation=""):
        def tile(aux):
            lift = int(mutation == ("auxiliary" if aux else "height"))
            vertices = [(0., 0., 0.), (1., float(lift), 0.), (0., 0., 1.)]
            poly = poly_bytes((0, 1, 2), flags=int(mutation == "flags"))
            return build_tile(vertices, [poly], trailer=bytes([version]) * 16)

        data = bytearray(build_nvdb([tile(False)], map_id=source.map_id, extra_surfaces=((b"aux", [tile(True)]),)))
        data[8:16] = version.to_bytes(8, "little")
        source.nav_path.write_bytes(data)
        return fingerprint(source)

    def preview(stamp):
        return handle(root, {"action": "terrain", "id": stamp})["island"]

    stamp = write_mesh(1)
    first = preview(stamp)
    store.save_overrides(first, {"revision": 8, "map_pins": [{"name": "keep", "x": 1, "y": 2}]})
    before = store.load_meta(first)
    for version in (2, 7, 42):
        updated = write_mesh(version)
        assert stamp != updated
        with pytest.raises(ValueError, match="SnapshotChanged"):
            preview(stamp)
        assert preview(updated) == first
        assert store.load_meta(first) == before
        assert store.load_overrides(first)["revision"] == 8
        stamp = updated
    read.assert_called_once()
    if change == "account":
        source = replace(source, uid="second")
        discover.return_value.append(source)
    elif change == "layer":
        source.btid_paths["OpenArea"].write_bytes(b"barricade")
    else:
        write_mesh(42, change)
    second = preview(fingerprint(source))
    assert second != first and not store.load_overrides(second)["map_pins"]
    assert read.call_count == 2


@pytest.mark.parametrize("editor", ["bind", "save"])
@pytest.mark.parametrize("changed", ["layer", "nav", "owner", "world"])
def test_snapshot_rewrite_can_hint_at_origin_but_never_select_or_publish(cache, editor, changed):
    from dataclasses import replace
    import json

    root, source, discover, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    history = ScanHistory(root)
    original = fingerprint(source)
    if editor == "bind":
        history.choose_snapshot(original, "")
    else:
        history.save(replace(history.settings(), snapshot=original))
    if changed == "layer":
        source.btid_paths["OpenArea"].write_bytes(b"changed")
    if changed == "nav":
        source.nav_path.write_bytes(b"changed")
    if changed == "owner":
        source = replace(source, uid="different-account")
    if changed == "world":
        source = replace(source, map_id=source.map_id + 1)
    replacement = fingerprint(source)
    outsider = replace(source, uid="unrelated-owner")
    for order in ([source, outsider], [outsider, source]):
        discover.return_value = order
        catalog = ScanHistory(root).catalog()
        assert "unrelated-owner" not in json.dumps(catalog)
        assert "source_version" not in json.dumps(catalog)
        assert [c["id"] for c in catalog["snapshots"] if c.get("sameSource")] == (
            [replacement] if changed in ("layer", "nav") else []
        )
        assert catalog["settings"]["snapshot"] == original
        with pytest.raises(ValueError, match="SnapshotChanged"):
            history.settings_for_scan(None)
    assert not any(c.get("sameSource") for c in history.choose_snapshot(replacement, original)["snapshots"])
    assert history.settings_for_scan(None)[1].stamp == replacement
    history.choose_snapshot("", replacement)
    assert not any(c.get("sameSource") for c in history.catalog()["snapshots"])
    read.assert_not_called()


def test_realignment_rejects_a_dialog_whose_selection_was_replaced(cache):
    root, source, discover, read = cache
    CacheAccess(root).decide("allowed")
    first = fingerprint(source)
    history = ScanHistory(root)
    history.choose_snapshot(first, "")
    history.choose_snapshot("", first)
    with pytest.raises(ValueError, match="SnapshotChanged"):
        handle(root, {"action": "register", "id": "missing", "settings": {"snapshot": first}})
    read.assert_not_called()


def test_candidate_labels_distinguish_accounts_without_exposing_player_ids(cache):
    from dataclasses import replace
    import json

    root, first, discover, _ = cache
    CacheAccess(root).decide("allowed")
    discover.return_value = [replace(first, uid=str(uid)) for uid in (983526453, 103988221)]
    snapshots = ScanHistory(root).catalog()["snapshots"]
    assert len({item["account"] for item in snapshots}) == 2
    assert all(item.uid not in json.dumps(snapshots) for item in discover.return_value)
    discover.return_value.reverse()
    assert sorted(snapshots, key=lambda x: x["id"]) == sorted(
        ScanHistory(root).catalog()["snapshots"], key=lambda x: x["id"],
    )


@pytest.mark.parametrize("confirmation", [None, False, 1, "true", True])
def test_legacy_fusions_cannot_supply_an_unverified_live_route(tmp_path, confirmation):
    from maapetit.agent.action._island_terrain import _terrain_grid

    store = IslandCacheStore(tmp_path / "islands")
    grid = _terrain_grid(Mock(), _world())
    meta = dict(map_revision="v1", game_cache={"scene": 2}, has_terrain=True)
    if confirmation is not None:
        meta.update(terrain_evidence={"confirmed": confirmation})
    store.save_meta("old", meta)
    store.save_grid("old", grid)
    store.save_pano("old", np.ones((grid.pano_h, grid.pano_w, 3), np.uint8))
    # Offline plans still use the original grid and its own embedded edges.
    route = IslandRouteMap.load(store, "old")
    assert route.grid.metadata.supports_map_ui is (confirmation is True)
    assert ("old" in store.list_island_ids()) is (confirmation is True)
    assert (store.motion_grid("old") is not None) is (confirmation is True)


@pytest.mark.parametrize("missing", ["nav", "layer"])
def test_unreadable_other_account_cannot_block_or_select_the_readable_one(cache, missing):
    from dataclasses import replace

    root, valid, discover, read = cache
    other = replace(_fixture(root.parent, 28), uid="other")
    access = CacheAccess(root)
    access.decide("allowed")
    old = fingerprint(other)
    (other.nav_path if missing == "nav" else other.btid_paths["OpenArea"]).unlink()
    for order in ([other, valid], [valid, other]):
        discover.return_value = order
        assert access.candidates() == {fingerprint(valid): valid}
        assert access.select(None, fingerprint(valid)).cache == valid
        with pytest.raises(ValueError, match="SnapshotChanged"):
            access.select(None, old)
        with pytest.raises(ValueError, match="ChooseSnapshot"):
            access.select(None)
    read.assert_not_called()


def test_history_with_a_saved_binding_still_requires_a_current_choice(cache):
    from maapetit.agent.navigation.map_panorama import StitchedPanorama

    root, source, discover, read = cache
    CacheAccess(root).decide("allowed")
    image = np.full((64, 80, 3), 160, np.uint8)
    meta = dict(stitch_mode="planar_grid", scale=1., game_cache=dict(
        uid=source.uid, map_id=source.map_id, scene=source.scene,
        snapshot_version=2, snapshot=fingerprint(source),
    ))
    key = ScanHistory(root).remember(StitchedPanorama(image, meta, None), image, "prior", "home")
    with pytest.raises(ValueError, match="ChooseSnapshot"):
        handle(root, {"action": "register", "id": key, "settings": {}})
    discover.assert_not_called()
    read.assert_not_called()


def test_import_selects_and_filters_a_single_discovery_even_with_another_broken_account(cache):
    from maapetit.agent.navigation.game_cache_map import select_cache_set

    root, selected, discover, _ = cache
    access = CacheAccess(root)
    access.decide("allowed")
    missing = _fixture(root.parent, 55)
    missing.nav_path.unlink()
    discover.return_value = [missing, selected]
    stamp = fingerprint(selected)
    assert select_cache_set(access=access, snapshot=stamp) == selected
    discover.assert_called_once()
    for options in ({"uid": "other"}, {"scene": 4}, {"map_id": 55}):
        assert select_cache_set(access=access, snapshot=stamp, **options) is None


def test_singleton_low_level_import_is_not_a_cache_choice(cache):
    from maapetit.agent.navigation.game_cache_map import select_cache_set

    root, _, _, read = cache
    access = CacheAccess(root)
    access.decide("allowed")
    with pytest.raises(ValueError, match="ChooseSnapshot"):
        select_cache_set(access=access)
    read.assert_not_called()


@pytest.mark.parametrize("mode", ["flat", "flat_cache"])
def test_external_photo_cannot_certify_itself_with_imported_metadata(cache, mode, monkeypatch):
    from maapetit.agent.navigation.flat_map import ChunkGrid, FlatMapBundle
    from maapetit.agent.navigation.map_objects import MapObjectResult
    from maapetit.agent.navigation.scan_history import ScanSettings

    root, source, discover, _ = cache
    fake_binding = dict(uid=source.uid, scene=2, map_id=source.map_id)
    px = np.random.default_rng(17).integers(42, 214, (320, 480, 3), np.uint8)
    grid = ChunkGrid((0., 160., 320., 480.), (0., 160., 320.), 160., 160.)
    bundle = FlatMapBundle(px, grid, .6, dict(game_cache=fake_binding, planet_name="island",
                                              has_terrain=True, terrain_evidence={"confirmed": True}))
    flat = root.parent / "external"
    bundle.save(flat)
    if mode == "flat_cache":
        CacheAccess(root).decide("allowed")
        ScanHistory(root).save(ScanSettings(snapshot=fingerprint(source)))
        monkeypatch.setattr(GameCacheSet, "infer_world_grid", lambda _: _world().grid)
    else:
        discover.side_effect = AssertionError("no cache for a flat photograph")
    detector = Mock()
    detector.detect.return_value = MapObjectResult()
    forbidden = Mock(side_effect=AssertionError("never generate a route grid from an unverified photo"))
    monkeypatch.setattr("maapetit.agent.action._island_flat.build_weighted_grid_from_panorama", forbidden)
    item = run_island_map_init(Mock(), cache_root=root, flat_map_dir=flat, map_source=mode,
                               detector=detector, export_diagnostic=False)
    assert item.succeeded and item.reason == "visual_ready"
    store = IslandCacheStore(root)
    meta = store.load_meta(item.island_id)
    assert meta["map_source"] == "visual"
    assert not {"world_grid", "game_cache", "terrain_evidence"} & meta.keys()
    assert store.load_grid(item.island_id) is None
    np.testing.assert_array_equal(store.load_pano(item.island_id), px)
    detector.detect.assert_called_once()
