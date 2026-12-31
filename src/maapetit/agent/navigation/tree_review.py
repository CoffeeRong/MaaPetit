"""Reassess tree detections on an immutable island without opening the game."""
from __future__ import annotations

from dataclasses import replace
import math
from typing import Any

from .island_cache import IslandCacheStore, map_revision, reviewed_trees
from .map_objects import ClassicalVoxelObjectDetector, MapObjectResult, TreeObject, merge_objects_incremental, visible_pixels
from .terrain_layers import add_tree_obstacles
from .weighted_grid import WeightedTraversableGrid, choose_tree_approach_point


def refresh_approach_points(objects: MapObjectResult, grid: WeightedTraversableGrid) -> MapObjectResult:
    def refresh(tree: TreeObject) -> TreeObject:
        x, y = choose_tree_approach_point(grid, *tree.trunk_xy)
        return replace(tree, approach_x=x, approach_y=y)

    return replace(objects, trees=[t if t.removed else refresh(t) for t in objects.trees])


def merge_scan_trees(
    previous: MapObjectResult, detected: MapObjectResult, overrides: dict[str, Any], *,
    shift: tuple[float, float] = (0., 0.), radius: float, cell: int,
) -> MapObjectResult:
    reserved = frozenset(uid for key in ("excluded_ids", "forced_ids", "runtime_false_positives", "miss_counts")
                         for uid in overrides[key])
    return merge_objects_incremental(
        previous, detected, shift_xy=shift, match_radius_px=radius, reserved_ids=reserved,
        registered_cell_px=cell, marked_ids=overrides.get("tree_marks", {}),
    )


def _same_image(
    previous: MapObjectResult, detected: MapObjectResult, edits: dict[str, Any], unit: int,
    *, registered: bool = False,
) -> MapObjectResult:
    # Only the same pixels can carry a reviewed crown without new evidence.
    # A newly captured map always goes through the registration checks.
    marked = edits["tree_marks"]
    # The flat PNG has lost the independent camera views and the earlier
    # registered image. A single-image pass cannot invalidate their agreement.
    fixed = [t for t in previous.trees if not t.removed and (
        t.id in marked or t.trunk is not None or t.detector in ("overlap_crown", "registered_crown")
        # Resampling into terrain coordinates can erase a small stem or
        # a seam measured on the original camera pixels.
        or (registered and t.detector in ("local_crown", "row_crown"))
    )]
    others = [t for t in detected.trees
              if not any(math.hypot(t.x-f.x, t.y-f.y) < 1.6 * unit for f in fixed)
              and not any(b.covers(t.x, t.y) for b in previous.buildings)]
    fresh = replace(detected, trees=[*fixed, *others], buildings=previous.buildings)
    return merge_scan_trees(previous, fresh, edits, radius=unit, cell=unit)


def redetect_saved_trees(
    store: IslandCacheStore, island: str, revision: str, edit_revision: int,
) -> dict[str, Any]:
    meta = store.load_meta(island) or {}
    edits = store.load_overrides(island)
    if not revision or map_revision(meta) != revision or edits["revision"] != edit_revision:
        raise ValueError("MapChanged")
    image, grid, old = store.load_pano(island), store.load_grid(island), store.load_objects(island)
    if image is None or old is None or meta.get("map_source") == "game_cache":
        raise ValueError("InvalidScan")
    if meta.get("map_source") == "visual":
        if image.shape[:2] != (meta.get("pano_h"), meta.get("pano_w")):
            raise ValueError("InvalidScan")
        pitch = float(meta["tile_px"])
        unit = round(pitch)
    elif grid is not None and image.shape[:2] == (grid.pano_h, grid.pano_w):
        unit = grid.resolution_px
        pitch = float(unit)
    else:
        raise ValueError("InvalidScan")
    mask = store.photo_visibility(island, meta)
    detected = ClassicalVoxelObjectDetector().detect(image, meta={
        "tile_px": pitch, "scale": pitch / 10., "valid_mask": mask if mask is not None else visible_pixels(image),
        "planar_grid": meta.get("stitch_mode") in ("planar_grid", "flat_wasd_rows"), "unwarp": meta.get("unwarp"),
        "flat_rectified": meta.get("flat_rectified", False), "chunk_grid": meta.get("chunk_grid"),
    })
    merged = _same_image(old, detected, edits, unit,
                         registered=grid is not None and bool(meta.get("scan_alignment")))
    before = {t.id for t in reviewed_trees(old.trees, edits)}
    current = reviewed_trees(merged.trees, edits)
    after = {t.id for t in current}
    if not detected.trees and before:
        raise ValueError("NoTreeEvidence")
    if grid is not None:
        add_tree_obstacles(grid, current)
        merged = refresh_approach_points(merged, grid)
    target = store.publish_tree_copy(island, meta, grid, merged, edits)
    return dict(island=target, trees=len(after), added=len(after-before), lost=len(before-after))
