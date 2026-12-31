"""Store a real scan for inspection and annotation without assuming world coordinates."""
from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import numpy as np

from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.map_objects import MapObjectDetector, MapObjectResult, visible_pixels
from maapetit.agent.navigation.map_panorama import StitchedPanorama
from maapetit.agent.navigation.map_rectify import slugify_planet_name
from maapetit.agent.navigation.minimap_bridge import MapBuildProgress


def detect_objects(
    source: StitchedPanorama, detector: MapObjectDetector, image: Frame, options: dict[str, Any],
) -> MapObjectResult:
    """Preserve independently confirmed row faces before any terrain projection."""
    result = detector.detect(image, meta=options)
    views = source.views
    if views is None or image.shape != source.image.shape:
        return result
    confirmed = 0
    trees = []
    for tree in result.trees:
        if tree.detector == "row_crown" and views.confirms(image, tree.bbox):
            tree = replace(tree, detector="overlap_crown")
            confirmed += 1
        trees.append(tree)
    return replace(result, trees=trees, meta={**result.meta, "row_confirmed": confirmed})


def save_photo(
    store: IslandCacheStore, source: StitchedPanorama, center: Frame, planet: str, detector: MapObjectDetector,
    progress: MapBuildProgress, *, reason: str = "",
) -> tuple[dict[str, Any], MapObjectResult]:
    """Keep real pixels, their objects and their capture measurements together.

    Use a fresh key even for indistinguishable names/thumbnails. No candidate
    cache, projected marks, speed calibration or grid can enter this record.
    """
    target = f"{slugify_planet_name(planet)}_{uuid4().hex[:12]}"
    data, image = source.metadata, source.image
    h, w = image.shape[:2]
    if min(h, w) < 64 or np.ptp(image[::8, ::8], axis=(0, 1)).max() < 8:
        raise ValueError("InvalidScan")
    # Detector scale only. A visual scan has neither a metric transform nor
    # a known world origin. Preserve coordinates in the native camera plane.
    # Preserve subpixel pitch. Rounding here can disable the detector's
    # downsampling path for an entire high-resolution scan.
    unit = max(6., w / WorldGrid().width)
    progress.stage("trees")
    mask = visible_pixels(image)
    extra_mask = None
    if source.valid_mask is not None:
        if source.valid_mask.shape != mask.shape:
            raise ValueError("InvalidScan")
        seen = np.count_nonzero(mask)
        np.logical_and(mask, source.valid_mask, out=mask)
        if seen != np.count_nonzero(mask):
            # Black padding is already losslessly represented in the PNG.
            # Only bright but excluded pixels require a separate mask.
            extra_mask = mask.view(np.uint8)
    objects = detect_objects(source, detector, image, {
        "tile_px": unit, "scale": unit / 10., "planar_grid": data.get("stitch_mode") in ("planar_grid", "flat_wasd_rows"),
        "valid_mask": mask, "flat_map": data.get("stitch_mode") == "flat_map",
    })
    fields = ("stitch_mode", "capture_plan", "tile_count", "raw_tile_count", "zoom", "scale", "capture_horizontal_scale")
    metadata = {key: data[key] for key in fields if key in data}
    metadata.update(planet_name=planet, tile_px=unit, terrain_reason=reason)
    progress.stage("saving")
    meta = store.publish_visual(target, image, center, objects, metadata, visibility=extra_mask)
    progress.ready(target, meta, w, h, objects.trees, 0)
    return meta, objects
