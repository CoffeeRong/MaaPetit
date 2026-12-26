"""Apply the same world-grid registration to a scan and its saved annotations."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from .map_objects import MapObjectResult, TreeObject
from .scan_alignment import ScanAlignment


class ScanRegistrationError(ValueError):
    """Publishing a scan would invalidate existing map coordinates."""


def _project_objects(objects: MapObjectResult, transform: ScanAlignment) -> MapObjectResult:
    trees: list[TreeObject] = []
    for tree in objects.trees:
        x, y = transform.to_map(tree.x, tree.y)
        if transform.includes(x, y):
            ax, ay = transform.to_map(tree.approach_x, tree.approach_y)
            trunk = transform.to_map(*tree.trunk) if tree.trunk else None
            trees.append(replace(tree, x=x, y=y, approach_x=ax, approach_y=ay, bbox=transform.box(tree.bbox),
                                 trunk=trunk if trunk and transform.includes(*trunk) else None))
    buildings = []
    for obj in objects.buildings:
        x, y = transform.to_map(obj.x, obj.y)
        box = transform.box(obj.bbox)
        if box[2] and box[3] and transform.includes(x, y):
            poly = tuple(transform.to_map(*p) for p in obj.polygon) if obj.polygon else None
            scale = box[2] * box[3] / max(1, obj.bbox[2] * obj.bbox[3])
            buildings.append(replace(obj, x=x, y=y, bbox=box, polygon=poly, area=obj.area * scale))
    return replace(objects, trees=trees, buildings=buildings)


def _project_marks(marks: dict[str, Any], transform: ScanAlignment) -> dict[str, Any]:
    result = dict(marks)
    changed = False
    for key in ("exclude_rects", "include_rects", "nav_blocks"):
        if marks.get(key):
            boxes = [transform.box(tuple(rect)) for rect in marks[key]]
            if any(not w or not h for _, _, w, h in boxes):
                raise ScanRegistrationError("MarkerOutsideMap")
            result[key] = [list(b) for b in boxes]
            changed = True
    if marks.get("map_pins"):
        pins = []
        for pin in marks["map_pins"]:
            x, y = transform.to_map(pin["x"], pin["y"])
            if not transform.includes(x, y):
                raise ScanRegistrationError("MarkerOutsideMap")
            pins.append({**pin, "x": round(x, 2), "y": round(y, 2)})
        result["map_pins"] = pins
        changed = True
    if changed:
        result["revision"] = int(marks.get("revision", 0)) + 1
    return result


@dataclass(frozen=True)
class RegisteredScan:
    """All old and new data are either in world-grid pixels or left untouched."""

    image: Frame
    objects: MapObjectResult
    valid: MaskBool
    old_objects: MapObjectResult | None
    overrides: dict[str, Any]
    alignment: ScanAlignment


def remap_tree_marks(
    old: MapObjectResult, merged: MapObjectResult, marks: dict[str, Any], cell_px: int,
) -> dict[str, Any]:
    """Keep a user's exclusions when isolated duplicate fragments become one crown.

    Do not transfer a choice to an unrelated new tree. Only a single survivor
    already matched to another old fragment can inherit marks.
    """
    old_ids = {t.id for t in old.trees}
    survivors = [t for t in merged.trees if not t.removed and t.id in old_ids]
    unmatched = set(merged.meta.get("removed_ids", ()))
    aliases = {}
    for tree in old.trees:
        if tree.id not in unmatched:
            continue
        near = [s for s in survivors if math.hypot(s.x - tree.x, s.y - tree.y) <= 1.35 * cell_px]
        if len(near) == 1:
            aliases[tree.id] = near[0].id
    if not aliases:
        return marks
    result = dict(marks)
    for key in ("excluded_ids", "forced_ids", "runtime_false_positives"):
        result[key] = sorted({aliases.get(uid, uid) for uid in marks[key]})
    # If two old marks disagree, do not operate on the combined tree.
    result["forced_ids"] = sorted(set(result["forced_ids"]) - set(result["excluded_ids"]))
    misses: dict[str, int] = {}
    for uid, count in marks["miss_counts"].items():
        key = aliases.get(uid, uid)
        misses[key] = max(misses.get(key, 0), count)
    result["miss_counts"] = misses
    if result != marks:
        result["revision"] = marks["revision"] + 1
    return result


def register_scan(
    image: Frame, objects: MapObjectResult, beach: MaskBool, *,
    previous: Frame | None = None, previous_meta: dict[str, Any] | None = None,
    old_objects: MapObjectResult | None = None, overrides: dict[str, Any],
) -> RegisteredScan | None:
    """Migrate from the old geometry using its own shoreline, not the new one.

    Return None for an unregistered first map. Reject an unsafe geometry change
    before publishing anything to a previously registered map.
    """
    old_meta = previous_meta or {}
    existing = old_meta.get("scan_alignment")
    old = None
    if previous is None and existing:
        raise ScanRegistrationError("MissingSourceMap")
    if previous is not None and existing:
        old = ScanAlignment.restore(old_meta, previous.shape[1], previous.shape[0])
        if old is None:
            raise ScanRegistrationError("InvalidScanAlignment")
    alignment = ScanAlignment.fit(image, beach, cell_px=old.cell_px if old else None)
    if not alignment:
        if existing:
            raise ScanRegistrationError("ScanAlignmentLost")
        return None
    if previous is not None:
        if old:
            if previous.shape[:2] != (beach.shape[0] * old.cell_px, beach.shape[1] * old.cell_px):
                raise ScanRegistrationError("WorldGridChanged")
        else:
            migration = ScanAlignment.fit(previous, beach, cell_px=alignment.cell_px)
            if not migration:
                raise ScanRegistrationError("PreviousAlignmentUnavailable")
            if old_objects:
                old_objects = _project_objects(old_objects, migration)
            overrides = _project_marks(overrides, migration)
    warped = alignment.render(image)
    valid = cv2.erode((warped.max(axis=2) > 6).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return RegisteredScan(warped, _project_objects(objects, alignment), valid, old_objects, overrides, alignment)
