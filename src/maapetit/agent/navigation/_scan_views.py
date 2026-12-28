"""Recover independent local views without rendering a second full atlas."""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from .scan_alignment import ScanAlignment


class ScanViews:
    """Transient, rectified tile geometry captured before world registration."""

    def __init__(self, tiles: Sequence[Frame], meta: dict[str, Any]) -> None:
        self._tiles = tuple(tiles)
        self._scale = float(meta["scale"])
        self._rect = np.linalg.inv(np.asarray(meta["H_rect"], dtype=np.float64))
        transforms = meta["tile_transforms"]
        self._origins = [(float(transforms[str(i)][0][2]), float(transforms[str(i)][1][2]))
                         for i in range(len(tiles))]

    def patches(self, alignment: ScanAlignment, x: int, y: int, radius: int) -> Iterator[Frame]:
        scan = alignment.scan_window(x, y, radius)
        low, high = scan.min(axis=(0, 1)), scan.max(axis=(0, 1))
        used: list[tuple[float, float]] = []
        for tile, origin in zip(self._tiles, self._origins):
            h, w = tile.shape[:2]
            if np.any(low < origin) or np.any(high >= np.asarray(origin) + np.array((w, h))*self._scale):
                continue
            # A turn can revisit the same position under a new tile number.
            if any(abs(a-origin[0]) + abs(b-origin[1]) < radius*.5 for a, b in used):
                continue
            rectified = (scan - np.asarray(origin, dtype=np.float32)) / self._scale
            local = cv2.perspectiveTransform(rectified, self._rect)
            if np.any(local < 1) or np.any(local >= (w-1, h-1)):
                continue
            used.append(origin)
            yield cv2.remap(tile, local[:, :, 0], local[:, :, 1], cv2.INTER_LINEAR)
