"""Identity of a saved island, independent of its name, thumbnail and pixel density."""
from __future__ import annotations

import hashlib
import math
from typing import Any

Meta = dict[str, Any]


def live_map(meta: Meta) -> bool:
    """A cached terrain paired with a photograph needs its own visual evidence.

    Keep older grids available for offline analysis. Neither a terrain-only
    preview nor a pre-verification fusion can guide physical movement.
    """
    if not meta or meta.get("updating") or meta.get("map_source") in ("visual", "game_cache"):
        return False
    proof = meta.get("terrain_evidence")
    return meta.get("game_cache") is None or (isinstance(proof, dict) and proof.get("confirmed") is True)


def terrain_key(meta: Meta) -> tuple[str, ...] | None:
    cache = meta.get("game_cache")
    if not isinstance(cache, dict):
        return None
    parts = tuple(cache.get(k) for k in ("uid", "scene", "map_id"))
    if any(type(value) not in (str, int) or not str(value).strip() for value in parts):
        return None
    return tuple(map(str, parts))


def terrain_stamp(meta: Meta) -> str | None:
    cache = meta.get("game_cache")
    if not isinstance(cache, dict) or not terrain_key(meta):
        return None
    version = cache.get("snapshot_version")
    if type(version) is not int or version != 2:
        return None
    # The full snapshot protects the original file read. Reuse matches the
    # geometry, account and layers across harmless container rewrites.
    stamp = cache.get("snapshot")
    content = cache.get("content", stamp)
    if not isinstance(stamp, str) or not isinstance(content, str):
        return None
    if any(len(v) != 24 or any(c not in "0123456789abcdef" for c in v) for v in (stamp, content)):
        return None
    return content


def _coordinates(meta: Meta) -> tuple[Any, ...] | None:
    grid = meta.get("world_grid")
    owner = terrain_key(meta)
    if not owner or not isinstance(grid, dict):
        return None
    axes = ("gx_min", "gz_min", "width", "height")
    if any(type(grid.get(k)) is not int for k in axes) or min(grid["width"], grid["height"]) <= 0:
        return None
    # Older captures omit the origin. Two such captures must agree on the
    # entire remaining transform. A malformed explicit origin is never absent.
    for k in ("meters_per_cell", "origin_gx", "origin_gz"):
        if k in grid and (type(grid[k]) not in (float, int) or not math.isfinite(grid[k])):
            return None
    if grid.get("meters_per_cell", 0) <= 0:
        return None
    return owner, *(grid.get(k) for k in (*axes, "meters_per_cell", "origin_gx", "origin_gz"))


def same_world(before: Meta, now: Meta) -> bool:
    key = _coordinates(before)
    return key is not None and key == _coordinates(now)


def switched_mode(before: Meta, now: Meta) -> bool:
    return (before.get("stitch_mode"), now.get("stitch_mode")) in (
        ("planar_grid", "flat_wasd_rows"), ("flat_wasd_rows", "planar_grid"),
    )


def _external(meta: Meta) -> bool:
    return meta.get("map_source") in ("flat", "flat_cache") and not meta.get("stitch_mode")


def _damaged(meta: Meta) -> bool:
    cache = meta.get("game_cache")
    if cache is None:
        return False
    if not isinstance(cache, dict) or not terrain_key(meta):
        return True
    version = cache.get("snapshot_version", 1)
    return type(version) is not int or (version != 1 and not terrain_stamp(meta))


def incompatible(before: Meta, now: Meta) -> bool:
    """External bundle coordinates and a game scan are different sources, even on the same island."""
    if before and "visual" in (before.get("map_source"), now.get("map_source")):
        return True
    if before and (_damaged(before) or _damaged(now)):
        return True
    old, new = terrain_key(before), terrain_key(now)
    if old and new and old != new:
        return True
    if (stamp := terrain_stamp(before)) and stamp != terrain_stamp(now):
        return True
    if old and new and before.get("world_grid") and now.get("world_grid") and not same_world(before, now):
        return True
    return bool(before and (_external(before) != _external(now)
                            or (before.get("map_source") == "game_cache") != (now.get("map_source") == "game_cache")))


def separate_id(origin: str, source: Meta, *, mode_copy: bool = False, attempt: int = 0) -> str:
    """Derive a repeatable slot. This is a lookup key, never proof of a match."""
    parts = [origin, *(terrain_key(source) or ()), terrain_stamp(source) or ""]
    if mode_copy:
        parts.append(str(source["stitch_mode"]))
    elif _external(source):
        parts.append("external")
    if attempt:
        parts.append(str(attempt))
    suffix = hashlib.sha256("/".join(parts).encode()).hexdigest()[:12]
    return f"{origin.rsplit('_', 1)[0]}_{suffix}"
