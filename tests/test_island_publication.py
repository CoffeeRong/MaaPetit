"""A published artifact must have the same access boundary as its permanent neighbours."""
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.jump_edges import build_jump_edges, load_or_build_jump_edges
from maapetit.agent.navigation.map_objects import MapObjectResult
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid


def _publish(store, name):
    image = np.full((128, 192, 3), 128, np.uint8)
    mask = np.zeros((8, 12), np.uint8)
    grid = WeightedTraversableGrid(np.ones(mask.shape, np.float32), mask.copy(), mask, resolution_px=16)
    store.publish_map(name, image, image, {}, grid, MapObjectResult(), {"revision": 0}, None)


@pytest.mark.parametrize("mode", ["new", "update", "copy", "terrain"])
def test_publish_starts_within_the_destination_access_boundary(tmp_path, monkeypatch, mode):
    store = IslandCacheStore(tmp_path / "islands")
    if mode in ("update", "copy"):
        _publish(store, "source")
    target = "source" if mode == "update" else "target"
    destination = store.island_dir(target)
    parent = destination if mode == "update" else store.root
    moves = []
    rename, replace = Path.rename, Path.replace

    def track(operation):
        def observe(path, dest):
            if dest == destination or (mode == "update" and Path(dest).parent == destination):
                # Windows preserves a move's original DACL. A private temporary
                # parent or a cache sibling cannot set the island's permissions.
                moves.append(path)
                assert path.is_relative_to(parent)
            return operation(path, dest)
        return observe

    monkeypatch.setattr(Path, "rename", track(rename))
    monkeypatch.setattr(Path, "replace", track(replace))
    if mode == "copy":
        with store.stage_copy("source", target, *store.revisions("source")) as staging:
            _publish(staging, target)
            assert not destination.exists()
    elif mode == "terrain":
        with store.stage_new(target) as staging:
            staging.save_meta(target, {"map_source": "game_cache"})
            assert not destination.exists()
    else:
        _publish(store, target)
    assert moves and all(not path.exists() for path in moves)
    assert store.load_meta(target) and set(p.name for p in store.root.iterdir()) <= {"source", target}


def test_jump_table_is_installed_from_a_sibling_and_failed_encoding_preserves_it(tmp_path, monkeypatch):
    path = tmp_path / "_terrain_cache" / "jump_edges.npz"
    height = np.zeros((16, 32), np.float32)
    height[:, 16:] = .6
    edges = build_jump_edges(height, np.ones_like(height, bool))
    assert len(edges) > 0
    staging = []
    encode = np.savez_compressed

    def record(stream, **arrays):
        staging.append(tuple(p for p in path.parent.iterdir() if p.is_file()))
        encode(stream, **arrays)

    monkeypatch.setattr(np, "savez_compressed", record)
    load_or_build_jump_edges(path, "v1", lambda: edges)
    assert len(staging) == 1 and len(staging[0]) == 1
    temporary, = staging[0]
    assert temporary.parent == path.parent and temporary != path and not temporary.exists()
    saved = path.read_bytes()
    monkeypatch.setattr(np, "savez_compressed", Mock(side_effect=OSError("disk full")))
    assert load_or_build_jump_edges(path, "v2", lambda: edges) is edges
    assert path.read_bytes() == saved and list(path.parent.iterdir()) == [path]
    reloaded = load_or_build_jump_edges(path, "v1", lambda: pytest.fail("Cache lost"))
    np.testing.assert_array_equal(reloaded.u, edges.u)
