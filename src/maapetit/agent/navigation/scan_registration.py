"""Apply the same world-grid registration to a scan and its saved annotations."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_water import open_water
from ._scan_relief import ScanRelief
from .bundle_stitcher import largest_valid_rect
from .flat_map import ChunkGrid, valid_world_score
from .map_objects import MapObjectResult, TreeObject
from .scan_alignment import ScanAlignment, ScanRegistrationError as ScanRegistrationError, verify_grid
from .scan_identity import same_world, terrain_stamp


class TreeReviewRequired(ScanRegistrationError):
    """A count collapse is reviewable only against the last published map."""

    def __init__(self, preview: Frame, before: int, after: int, lost: int) -> None:
        super().__init__("TreeReviewRequired")
        self.preview = preview
        self.before = before
        self.after = after
        self.lost = lost


def check_tree_changes(old: MapObjectResult, merged: MapObjectResult, image: Frame, cell: int) -> None:
    previous = [t for t in old.trees if not t.removed]
    current = [t for t in merged.trees if not t.removed]
    # Unrelated new detections must not mask disappearances.
    survivors = {t.id for t in current}
    lost = sum(t.id not in survivors for t in previous)
    if len(previous) < 10 or lost < max(4, len(previous) * .10):
        return
    # Show only differences. Crosses remain distinguishable from circles
    # when the preview is downsampled or viewed without colour.
    preview = image.copy()
    known = {t.id for t in previous}
    for tree in previous:
        if tree.id not in survivors:
            cv2.drawMarker(preview, (round(tree.x), round(tree.y)), (45, 45, 245),
                           cv2.MARKER_TILTED_CROSS, 4 * cell, max(2, cell // 2), cv2.LINE_AA)
    for tree in current:
        if tree.id not in known:
            cv2.circle(preview, (round(tree.x), round(tree.y)), 2 * cell, (255, 105, 25),
                       max(2, cell // 2), cv2.LINE_AA)
    raise TreeReviewRequired(preview, len(previous), len(current), lost)


def adjust_scan_geometry(meta: dict[str, Any], affine: Frame, *, resize: bool = False) -> None:
    """图块使用当前采样比例下的局部像素，地图地标使用输出画布像素。"""
    def point(xy: Sequence[float] | Frame) -> list[float]:
        x, y = affine @ np.array([xy[0], xy[1], 1.])
        return [float(x), float(y)]

    tiles = {}
    for key, raw in (meta.get("tile_transforms") or {}).items():
        matrix = np.asarray(raw, dtype=np.float64)
        linear = matrix[:, :2] if resize else affine[:, :2] @ matrix[:, :2]
        tiles[key] = np.column_stack((linear, point(matrix[:, 2]))).tolist()
    if tiles:
        meta["tile_transforms"] = tiles
    if "origin_px" in meta:
        meta["origin_px"] = point(meta["origin_px"])
    if "landmarks" in meta:
        meta["landmarks"] = {key: point(p) for key, p in meta["landmarks"].items()}
    if "walkable_bounds" in meta:
        left, top, right, bottom = meta["walkable_bounds"]
        corners = [point((x, y)) for x in (left, right) for y in (top, bottom)]
        xs, ys = zip(*corners)
        meta["walkable_bounds"] = [min(xs), min(ys), max(xs), max(ys)]
    if "south_pier" in meta.get("landmarks", {}):
        meta["pier_x"] = meta["landmarks"]["south_pier"][0]


def project_objects(objects: MapObjectResult, transform: ScanAlignment) -> MapObjectResult:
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
    display_bounds: tuple[int, int, int, int] | None = None

    def verified_geometry(
        self, beach: MaskBool | None = None, tidal: MaskBool | None = None,
    ) -> dict[str, Any]:
        """Describe the published surface only after checking its final crop."""
        geometry = self.alignment.describe()
        if self.display_bounds is not None:
            geometry["display_bounds"] = list(self.display_bounds)
        if beach is None and tidal is None:
            return geometry
        cell = self.alignment.cell_px
        if (beach is None or beach.ndim != 2 or self.valid.shape != (beach.shape[0]*cell, beach.shape[1]*cell)
                or (tidal is not None and tidal.shape != beach.shape)):
            raise ScanRegistrationError("WorldGridChanged")
        # A close contour fit cannot establish coverage at the four edges.
        coverage = self.shoreline_coverage(beach)
        if coverage < .99:
            raise ScanRegistrationError("ShorelineClipped")
        geometry.update(beach_coverage=round(coverage, 4), tidal_cells=self.check_coastal_cells(beach, tidal))
        return geometry

    def with_tidal_water(self, shore: MaskBool, tidal: MaskBool, south: Frame) -> RegisteredScan:
        """Extend only a measured southern tidal edge. Preserve visible pixels and alpha holes."""
        if shore.shape != tidal.shape:
            raise ScanRegistrationError("WorldGridChanged")
        cell = self.alignment.cell_px
        ys, xs = np.nonzero(tidal & ~shore)
        x, y = xs * cell + cell // 2, ys * cell + cell // 2
        missing = ~self.valid[y, x]
        if not missing.any():
            return self
        left, top, right, bottom = largest_valid_rect(self.valid)
        end = min(len(self.image), int(y[missing].max()) + cell//2)
        if (np.any((y[missing] < bottom) | (x[missing] < left) | (x[missing] >= right))
                or end - bottom > min(256, len(self.image)//8)):
            raise ScanRegistrationError("CoastClipped")
        # Never turn a missing beach, a hole in the interior or a cut side into water.
        by = np.nonzero(shore)[0]
        if (by * cell + cell//2 >= bottom).any():
            raise ScanRegistrationError("CoastClipped")
        patch = self.alignment.sample_south(south, bottom, end)
        if patch is None:
            raise ScanRegistrationError("CoastClipped")
        valid = self.valid.copy()
        take = (self.image[bottom:end].max(axis=2) == 0) & open_water(patch)
        valid[bottom:end] |= cv2.erode(take.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        if not valid[y, x].all():
            raise ScanRegistrationError("CoastClipped")
        image = self.image.copy()
        image[bottom:end][take] = patch[take]
        return replace(self, image=image, valid=valid, display_bounds=(left, top, right-left, end-top))

    def check_coastal_cells(self, shore: MaskBool, tidal: MaskBool | None) -> int:
        """Check grid centers against the actual display rectangle after relief and alpha cropping."""
        if tidal is not None and tidal.shape != shore.shape:
            raise ScanRegistrationError("WorldGridChanged")
        cell = self.alignment.cell_px
        if self.display_bounds is None:
            left, top, right, bottom = largest_valid_rect(self.valid)
        else:
            left, top, width, height = self.display_bounds
            right, bottom = left+width, top+height
        ys, xs = np.nonzero(shore if tidal is None else tidal | shore)
        x, y = xs * cell + cell // 2, ys * cell + cell // 2
        outside = (x < left) | (x >= right) | (y < top) | (y >= bottom)
        if np.any(outside) or not self.valid[y, x].all():
            raise ScanRegistrationError("CoastClipped")
        return 0 if tidal is None else int(tidal.sum())

    def shoreline_coverage(self, beach: MaskBool) -> float:
        """Measure observed beach cells independently of the contour match score."""
        coverage = cv2.resize(self.valid.astype(np.float32), beach.shape[::-1], interpolation=cv2.INTER_AREA)
        return float(np.count_nonzero(beach & (coverage >= .8)) / max(1, np.count_nonzero(beach)))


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


@dataclass(frozen=True, slots=True)
class _SquareReference:
    cell: int
    needs_confirmation: bool
    relief: ScanRelief | None

    def plane(self, image: Frame) -> Frame:
        return self.relief.warp(image, inverse=True) if self.relief else image


def _change_surface(
    objects: MapObjectResult, old: ScanAlignment | ScanRelief | None, new: ScanAlignment | ScanRelief | None,
) -> MapObjectResult:
    """Relief affects visible crowns only. Trunks, approaches and edits stay in world coordinates."""
    trees = []
    for tree in objects.trees:
        x, y = old.surface(tree.x, tree.y, inverse=True) if old else (tree.x, tree.y)
        if new:
            x, y = new.surface(x, y)
        left, top, w, h = tree.bbox
        trees.append(replace(tree, x=x, y=y, bbox=(left, top+round(y-tree.y), w, h)))
    return replace(objects, trees=trees)


def _grid_relief(meta: dict[str, Any], image: Frame) -> ScanRelief | None:
    try:
        return ScanRelief.from_grid(meta, image)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ScanRegistrationError("InvalidScanAlignment") from exc


def correct_grid_surface(
    image: Frame, terrain: Frame, cell: int, meta: dict[str, Any], before: dict[str, Any],
    old_objects: MapObjectResult | None,
) -> tuple[Frame, MapObjectResult | None]:
    """Correct a measured grid on the same surface used to match future viewports."""
    previous = _grid_relief(before, image)
    # Keep legacy supersampled canvases at their original resolution.
    # They cannot store a bounded, reversible grid relief.
    fit = ScanRelief.measure(image, terrain, cell) if max(image.shape[:2]) <= 4096 else None
    meta.pop("grid_relief_px", None)
    if fit:
        meta["grid_relief_px"] = fit.describe()
        image = fit.warp(image)
    if old_objects and (fit or previous):
        old_objects = _change_surface(old_objects, previous, fit)
    return image, old_objects


def camera_to_grid(
    previous: Frame | None, before: dict[str, Any], image: Frame, now: dict[str, Any],
    beach: MaskBool, terrain: Frame, cell: int, log_fn: Callable[[str], None],
    objects: MapObjectResult | None, overrides: dict[str, Any],
) -> tuple[MapObjectResult | None, dict[str, Any]]:
    """Validate both grids before transferring anything to a separately published flat scan."""
    if previous is None:
        raise ScanRegistrationError("MissingSourceMap")
    old = ScanAlignment.restore(before, previous.shape[1], previous.shape[0])
    coverage = (before.get("scan_alignment") or {}).get("beach_coverage") if old else None
    if (not old or not isinstance(coverage, (float, int)) or isinstance(coverage, bool) or not .99 <= coverage <= 1.
            or before.get("tile_px") != old.cell_px):
        raise ScanRegistrationError("InvalidScanAlignment")
    grid = ChunkGrid.from_canvas(now, image.shape[1], image.shape[0])
    if (not grid or not grid.registered(now) or not same_world(before, now)
            or not terrain_stamp(before) or terrain_stamp(before) != terrain_stamp(now) or terrain.shape != beach.shape
            or beach.shape != (grid.cells_y, grid.cells_x)
            or previous.shape[:2] != (grid.cells_y * old.cell_px, grid.cells_x * old.cell_px)):
        raise ScanRegistrationError("WorldGridChanged")
    # The independent check may veto a conflicting capture. It never moves
    # the square lattice, even for a sharp, non-zero local correlation peak.
    now["grid_check"] = verify_grid(old.camera_plane(previous), image, beach, terrain, log_fn)
    scale = old.to_grid(cell)
    if objects:
        objects = project_objects(_change_surface(objects, old, None), scale)
    return objects, _project_marks(overrides, scale)


def _square_reference(
    previous: Frame, before: dict[str, Any], now: dict[str, Any], beach: MaskBool,
) -> _SquareReference | None:
    """Dimensions alone cannot tell two islands apart. Never reuse a stale camera calibration."""
    if before.get("stitch_mode") != "flat_wasd_rows" or not before.get("flat_rectified"):
        return None
    source, current = before.get("game_cache"), now.get("game_cache")
    if source is None or current is None:
        return None
    world = before.get("world_grid")
    if (not same_world(before, now) or not isinstance(world, dict)
            or (world.get("height"), world.get("width")) != beach.shape):
        raise ScanRegistrationError("WorldGridChanged")
    if source.get("snapshot_version") != 2:
        return None
    grid = ChunkGrid.from_canvas(before, previous.shape[1], previous.shape[0])
    if not grid or not grid.has_terrain_identity(before):
        raise ScanRegistrationError("WorldGridChanged")
    if terrain_stamp(before) != terrain_stamp(now):
        raise ScanRegistrationError("WorldGridChanged")
    # Legacy captures computed a score but never wrote the field. They need
    # independent agreement on the current surface before migrating any marks.
    raw = before["chunk_grid"]
    legacy = "world_score" not in raw
    if not legacy and not valid_world_score(raw["world_score"]):
        raise ScanRegistrationError("WorldGridChanged")
    return _SquareReference(previous.shape[1] // grid.cells_x, legacy, _grid_relief(before, previous))


def reuse_square_grid(
    previous: Frame, before: dict[str, Any], image: Frame, now: dict[str, Any], beach: MaskBool,
    terrain: Frame, cell: int, log_fn: Callable[[str], None],
) -> bool:
    """Two verified square canvases already share coordinates. Never move marks by texture drift."""
    ref = _square_reference(previous, before, now, beach)
    if ref is None:
        return False
    if ref.cell != cell or previous.shape != image.shape or terrain.shape != beach.shape:
        raise ScanRegistrationError("WorldGridChanged")
    now["grid_check"] = verify_grid(image, ref.plane(previous), beach, terrain, log_fn)
    if ref.needs_confirmation and not now["grid_check"].get("grid_supported"):
        raise ScanRegistrationError("GridAlignmentUnavailable")
    return True


def register_scan(
    image: Frame, objects: MapObjectResult, beach: MaskBool, *,
    previous: Frame | None = None, previous_meta: dict[str, Any] | None = None,
    current_meta: dict[str, Any] | None = None,
    old_objects: MapObjectResult | None = None, overrides: dict[str, Any], terrain: Frame | None = None,
    log_fn: Callable[[str], None] | None = None, south: Frame | None = None,
) -> RegisteredScan | None:
    """Preserve an existing world grid. Fit legacy scans using their own shorelines.

    Return None for an unregistered first map. Reject an unsafe geometry change
    before publishing anything to a previously registered map.
    """
    old_meta = previous_meta or {}
    existing = old_meta.get("scan_alignment")
    old = None
    ref = None
    if previous is None and existing:
        raise ScanRegistrationError("MissingSourceMap")
    if previous is not None and existing:
        old = ScanAlignment.restore(old_meta, previous.shape[1], previous.shape[0])
        if old is None:
            raise ScanRegistrationError("InvalidScanAlignment")
    elif previous is not None and current_meta is not None:
        ref = _square_reference(previous, old_meta, current_meta, beach)
    alignment = ScanAlignment.fit(
        image, beach, cell_px=old.cell_px if old else None, terrain=terrain, log_fn=log_fn,
        south=south, grid_reference=ref.plane(previous) if ref and previous is not None else None,
    )
    if not alignment:
        if existing:
            raise ScanRegistrationError("ScanAlignmentLost")
        return None
    if ref and ref.needs_confirmation and not alignment.supports_grid:
        raise ScanRegistrationError("GridAlignmentUnavailable")
    if previous is not None:
        if old:
            if previous.shape[:2] != (beach.shape[0] * old.cell_px, beach.shape[1] * old.cell_px):
                raise ScanRegistrationError("WorldGridChanged")
        else:
            migration = alignment.from_grid(ref.cell) if ref else ScanAlignment.fit(previous, beach, cell_px=alignment.cell_px)
            if migration:
                if old_objects:
                    if ref and ref.relief:
                        old_objects = _change_surface(old_objects, ref.relief, None)
                    old_objects = project_objects(old_objects, migration)
                if not ref or ref.cell != alignment.cell_px:
                    overrides = _project_marks(overrides, migration)
            elif any(value for key, value in overrides.items() if key != "revision"):
                raise ScanRegistrationError("PreviousAlignmentUnavailable")
            else:
                # 旧错位图只有自动检测结果时允许重建，不能沿用其错误的树木坐标或编号。
                old_objects = None
        if old_objects and (ref or (old and old_meta.get("stitch_mode") == "planar_grid")):
            old_objects = _change_surface(old_objects, old, alignment)
    warped = alignment.render(image)
    valid = cv2.erode((warped.max(axis=2) > 6).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return RegisteredScan(warped, project_objects(objects, alignment), valid, old_objects, overrides, alignment)
