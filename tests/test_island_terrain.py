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
from maapetit.agent.navigation.scan_history import fingerprint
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
