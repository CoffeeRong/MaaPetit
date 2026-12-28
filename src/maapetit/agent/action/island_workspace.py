"""Offline map review. Inputs are immutable history slots, output is a new island."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import sys
from typing import Any
from uuid import uuid4

import cv2

from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.map_nameplate import nameplate, save_nameplate
from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings
from maapetit.agent.navigation.scan_registration import ScanRegistrationError


class _Diagnostics:
    @staticmethod
    def log(message: str, **_: Any) -> None:
        print(message, file=sys.stderr)


def register_copy(store: IslandCacheStore, key: str, settings: ScanSettings) -> dict[str, Any]:
    from .island_map import _assemble_island_scan, _probe_game_cache_world, compute_center_dhash

    access = CacheAccess(store.root)
    if access.status() != "allowed":
        raise ValueError("CacheAccessRequired")
    source, center, origin, planet = ScanHistory(store.root).restore(key)
    before = store.load_meta(origin) or {}
    revision = map_revision(before)
    edits = store.load_overrides(origin)["revision"]
    runtime = _Diagnostics()
    cache, world = _probe_game_cache_world(runtime, access, source.metadata, None, settings.snapshot)
    if not cache or not world:
        raise ValueError("SnapshotChanged" if settings.snapshot else "TerrainUnavailable")
    if store.resolve_import_id(origin, source.metadata) != origin:
        raise ValueError("MapChanged")
    pano = IslandPanoramaCache(cache_dir=store.root)
    pano.bind_horizontal_scale(float(source.metadata.get("capture_horizontal_scale", 1.)))
    cfg, rect = pano.max_zoom_rectification()
    scan = _assemble_island_scan(
        runtime, store=store, island_id=origin, source=source, detector=ClassicalVoxelObjectDetector(),
        resolution_px=6, cache_world=world, chosen_cache=cache, rect_cfg=cfg, h_rect=rect, preserve=bool(revision),
        # A requested copy never replaces the original or its corrections.
        allow_tree_loss=True,
    )
    if not scan.meta.get("scan_alignment") or scan.grid.terrain is None:
        raise ValueError("TerrainUnavailable")
    if (map_revision(store.load_meta(origin) or {}) != revision or
            store.load_overrides(origin)["revision"] != edits):
        raise ValueError("MapChanged")
    target = f"{planet}_{uuid4().hex[:12]}"
    store.island_dir(target).mkdir(parents=True, exist_ok=False)
    scan.meta.update(island_id=target, planet_name=planet, center_dhash=compute_center_dhash(center),
                     updated_at=dt.datetime.now().isoformat(timespec="seconds"))
    store.publish_map(target, scan.image, center, scan.meta, scan.grid, scan.objects,
                      scan.overrides, store.load_calibration(origin))
    return dict(island=target, trees=sum(not t.removed for t in scan.objects.trees),
                coverage=scan.meta["scan_alignment"]["beach_coverage"])


def handle(root: Path, request: dict[str, Any]) -> dict[str, Any]:
    if request["action"] == "nameplate":
        name = save_nameplate(root, request["name"]) if "name" in request else nameplate(root)
        return {"name": name}
    if request["action"] == "cacheAccess":
        access = CacheAccess(root)
        if "decision" in request:
            access.decide(request["decision"])
        return {"cacheAccess": access.status()}
    history = ScanHistory(root)
    if request["action"] == "list":
        return history.catalog(request.get("screen"))
    settings = ScanSettings.parse(request["settings"])
    if request["action"] == "save":
        history.save(settings)
        return history.catalog(request.get("screen"))
    if request["action"] == "register":
        return register_copy(IslandCacheStore(root), request["id"], settings)
    raise ValueError("InvalidScan")


def main() -> None:
    try:
        result = handle(Path(sys.argv[1]), json.load(sys.stdin))
    except (KeyError, TypeError, ValueError, OSError, ScanRegistrationError, cv2.error) as exc:
        reason = str(exc)
        result = {"error": reason if reason.isascii() and reason.isidentifier() else "InvalidScan"}
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
