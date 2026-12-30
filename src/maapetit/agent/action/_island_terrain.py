"""Build an offline planning map directly from one authorized terrain snapshot."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.game_cache import GameCacheWorld
from maapetit.agent.navigation.game_cache_map import world_grid_meta
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.minimap_bridge import MapBuildProgress
from maapetit.agent.navigation.terrain_cost import TERRAIN_WATER_DEEP
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid
from ._island_flat import attach_terrain


def _terrain_grid(runtime: Any, world: GameCacheWorld) -> WeightedTraversableGrid:
    # One navigation cell per world cell. The display scale never determines
    # coverage, walkability or the height of an edge.
    rows, cols = world.grid.height, world.grid.width
    shape = (rows, cols)
    if (world.nav.height.shape != shape or world.nav.coverage.shape != shape
            or not np.isfinite(world.grid.meters_per_cell) or world.grid.meters_per_cell <= 0
            or not world.layers or any(layer.mask.shape != shape for layer in world.layers.values())):
        raise ValueError("TerrainUnavailable")
    pixels = 16
    grid = WeightedTraversableGrid(
        cost=np.full(shape, np.inf, np.float32), jump_mask=np.zeros(shape, np.uint8),
        terrain_code=np.full(shape, TERRAIN_WATER_DEEP, np.uint8),
        resolution_px=pixels, pano_w=cols * pixels, pano_h=rows * pixels,
    )
    # Start entirely blocked. Only observed, traversable terrain can open
    # cells, using the same water, pier, obstruction and jump rules as scans.
    if not attach_terrain(runtime, grid, world, world.grid.meters_per_cell, fuse_exact_cells=True):
        raise ValueError("TerrainUnavailable")
    return grid


def build_terrain_map(
    runtime: Any, store: IslandCacheStore, snapshot: str, root: Path | str | None = None,
    *, progress: MapBuildProgress | None = None,
) -> str:
    """The desktop and the cache-only task share selection and publication."""
    source = CacheAccess(store.root).select(root, snapshot)
    chosen, snapshot = source.cache, source.stamp
    target = f"terrain_{source.content}"
    # Existing raw-key maps remain usable for that exact revision only.
    legacy = f"terrain_{snapshot}"
    if not store.island_dir(target).exists() and store.island_dir(legacy).exists():
        target = legacy
    folder = store.island_dir(target)
    if folder.exists():
        meta = store.load_meta(target) or {}
        grid = store.load_grid(target)
        info = meta.get("game_cache")
        if (meta.get("map_source") != "game_cache" or not map_revision(meta) or meta.get("island_id") != target
                or not isinstance(info, dict)
                or info.get("content", info.get("snapshot")) != (snapshot if target == legacy else source.content)
                or (target == legacy and info.get("snapshot") != snapshot)
                or info.get("scene") != chosen.scene or info.get("map_id") != chosen.map_id
                or meta.get("planet_name") != str(chosen.map_id) or grid is None or grid.terrain is None
                or (meta.get("pano_w"), meta.get("pano_h")) != (grid.pano_w, grid.pano_h)
                or not (folder / "cache_terrain.png").is_file()):
            raise ValueError("MapChanged")
        source.verify()
        if map_revision(store.load_meta(target) or {}) != map_revision(meta):
            raise ValueError("MapChanged")
        return target

    # Clearance polygons only assist object recognition on a photographic scan.
    world = chosen.to_world_grid(samples=4)
    if progress:
        progress.stage("terrain", planet=str(chosen.map_id), size=(world.grid.width, world.grid.height))
    grid = _terrain_grid(runtime, world)
    meta = dict(planet_name=str(chosen.map_id), world_grid=world_grid_meta(world.grid),
                game_cache=dict(snapshot=snapshot, content=source.content, scene=chosen.scene, map_id=chosen.map_id, layers=sorted(world.layers)))
    if progress:
        progress.stage("saving")
    with store.stage_new(target) as staging:
        staging.save_terrain_map(target, grid, meta)
        source.verify()
    return target
