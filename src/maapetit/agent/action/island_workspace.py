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
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision, reviewed_trees
from maapetit.agent.navigation.map_nameplate import nameplate, save_nameplate
from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings
from maapetit.agent.navigation.scan_identity import incompatible
from maapetit.agent.navigation.scan_registration import ScanRegistrationError
from maapetit.agent.navigation.tree_review import redetect_saved_trees


class _Diagnostics:
    @staticmethod
    def log(message: str, **_: Any) -> None:
        print(message, file=sys.stderr)


def register_copy(
    store: IslandCacheStore, key: str, settings: ScanSettings, *, review: tuple[str, str, int] | None = None,
) -> dict[str, Any]:
    from .island_map import _assemble_island_scan, _probe_game_cache_world, compute_center_dhash

    access = CacheAccess(store.root)
    if access.status() != "allowed":
        raise ValueError("CacheAccessRequired")
    history = ScanHistory(store.root)
    if review is None:
        history.require_snapshot(settings.snapshot)
    source, center, origin, planet = history.restore(key)
    before = store.load_meta(origin) or {}
    revision = map_revision(before)
    overrides = store.load_overrides(origin)
    edits = overrides["revision"]
    previous_ids: set[str] = set()
    if review is not None:
        if (origin, revision, edits) != review:
            raise ValueError("MapChanged")
        stamp = (source.metadata.get("game_cache") or {}).get("snapshot")
        if not isinstance(stamp, str) or not stamp:
            raise ValueError("SnapshotChanged")
        old = store.load_objects(origin)
        if old is None:
            raise ValueError("MapChanged")
        previous_ids = {t.id for t in reviewed_trees(old.trees, overrides)}
        settings = ScanSettings(snapshot=stamp)
    runtime = _Diagnostics()
    cache, world = _probe_game_cache_world(runtime, access, source.metadata, None, settings.snapshot)
    if not cache or not world:
        access.require()
        raise ValueError("SnapshotChanged")
    # The history slot names its own source. Resolving a new automatic
    # import here could redirect the user's edits to a newer sibling.
    visual = before.get("map_source") == "visual"
    if not visual and incompatible(before, source.metadata):
        raise ValueError("MapChanged")
    pano = IslandPanoramaCache(cache_dir=store.root)
    pano.bind_horizontal_scale(float(source.metadata.get("capture_horizontal_scale", 1.)))
    cfg, rect = pano.max_zoom_rectification()
    scan = _assemble_island_scan(
        runtime, store=store, island_id=uuid4().hex if visual else origin, source=source,
        detector=ClassicalVoxelObjectDetector(), resolution_px=6, cache_world=world,
        chosen_cache=cache.cache, rect_cfg=cfg, h_rect=rect, preserve=bool(revision) and not visual,
        # A requested copy never replaces the original or its corrections.
        allow_tree_loss=True, cache_jumps=False,
    )
    if not scan.meta.get("scan_alignment") or scan.grid.terrain is None:
        raise ValueError("TerrainUnavailable")
    target = f"{planet}_{uuid4().hex[:12]}"
    scan.meta.update(island_id=target, planet_name=planet, center_dhash=compute_center_dhash(center),
                     updated_at=dt.datetime.now().isoformat(timespec="seconds"))
    with store.stage_copy(origin, target, revision, edits) as staging:
        staging.publish_map(target, scan.image, center, scan.meta, scan.grid, scan.objects,
                            scan.overrides, scan.copy_calibration(store, origin))
        cache.verify()
        if review is None:
            history.require_snapshot(settings.snapshot)
    current = {t.id for t in reviewed_trees(scan.objects.trees, scan.overrides)}
    result = dict(island=target, trees=len(current), coverage=scan.meta["scan_alignment"]["beach_coverage"])
    if review is not None:
        result.update(added=len(current - previous_ids), lost=len(previous_ids - current))
    return result


def handle(root: Path, request: dict[str, Any]) -> dict[str, Any]:
    if request["action"] == "nameplate":
        name = save_nameplate(root, request["name"]) if "name" in request else nameplate(root)
        return {"name": name}
    if request["action"] == "cacheAccess":
        access = CacheAccess(root)
        if "decision" in request:
            access.decide(request["decision"])
        return {"cacheAccess": access.status()}
    if request["action"] == "terrain":
        from ._island_terrain import build_terrain_map

        snapshot = request.get("id")
        if not isinstance(snapshot, str) or len(snapshot) != 24:
            raise ValueError("ChooseSnapshot")
        island = build_terrain_map(_Diagnostics(), IslandCacheStore(root), snapshot)
        # The reusable terrain ID can survive a rewrite. Task selection is
        # always tied to the exact revision, including at preview completion.
        return {"island": island, "taskBound": ScanHistory(root).preview_settings().snapshot == snapshot}
    history = ScanHistory(root)
    if request["action"] in ("treeHistory", "redetectTrees"):
        island = request["island"]
        if not isinstance(island, str) or not island:
            raise ValueError("InvalidScan")
        entries = history.tree_reviews(island)
        if request["action"] == "treeHistory":
            return dict(scans=entries, access=CacheAccess(root).status())
        revision, edits = request["revision"], request["edits"]
        if not isinstance(revision, str) or not revision or type(edits) is not int:
            raise ValueError("MapChanged")
        store = IslandCacheStore(root)
        key = request.get("id")
        if key is None:
            return redetect_saved_trees(store, island, revision, edits)
        if not any(d["id"] == key for d in entries):
            raise ValueError("InvalidScan")
        return register_copy(store, key, ScanSettings(), review=(island, revision, edits))
    if request["action"] == "list":
        return history.catalog(request.get("screen"))
    if request["action"] == "save" and "snapshot" in request:
        if "settings" in request:
            raise ValueError("InvalidScan")
        return history.choose_snapshot(request["snapshot"], request.get("expectedSnapshot"), request.get("screen"))
    settings = ScanSettings.parse(request["settings"])
    if request["action"] == "save":
        history.save(settings, expected=request.get("expectedSnapshot"))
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
