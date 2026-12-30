"""Store a real scan for inspection and annotation without assuming world coordinates."""
from __future__ import annotations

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
    mask = source.valid_mask if source.valid_mask is not None else visible_pixels(image)
    objects = detector.detect(image, meta={
        "tile_px": unit, "scale": unit / 10., "planar_grid": data.get("stitch_mode") == "planar_grid",
        "valid_mask": mask, "flat_map": data.get("stitch_mode") == "flat_map",
    })
    fields = ("stitch_mode", "capture_plan", "tile_count", "raw_tile_count", "zoom", "scale", "capture_horizontal_scale")
    metadata = {key: data[key] for key in fields if key in data}
    metadata.update(planet_name=planet, tile_px=unit, terrain_reason=reason)
    progress.stage("saving")
    meta = store.publish_visual(target, image, center, objects, metadata)
    progress.ready(target, meta, w, h, objects.trees, 0)
    return meta, objects
