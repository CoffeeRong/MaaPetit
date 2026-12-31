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
        yield from self._samples(alignment.scan_window(x, y, radius), radius)

    def confirms(self, image: Frame, box: tuple[int, int, int, int]) -> bool:
        """Corroborate an observed face and its base without searching for new centers."""
        x, y, w, h = box
        end = y+h+h//2
        if min(w, h) < 8 or x < 0 or y < 0 or x+w > image.shape[1] or end > len(image):
            return False
        # A long horizontal step has a light top and a dark base, but no
        # lateral silhouette. Both axes must agree at the same displacement.
        ref = cv2.cvtColor(image[y:end, x:x+w], cv2.COLOR_BGR2GRAY)
        sides = cv2.Sobel(ref, cv2.CV_32F, 1, 0)
        if sides.std() < 8 or ref.std() < 8:
            return False
        pad = max(2, round(.15*min(w, h)))
        scan = np.stack(np.meshgrid(np.arange(x-pad, x+w+pad, dtype=np.float32),
                                    np.arange(y-pad, end+pad, dtype=np.float32)), axis=-1)
        seen = 0
        for patch in self._samples(scan, min(w, h)):
            gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
            peaks = cv2.matchTemplate(gray, ref, cv2.TM_CCOEFF_NORMED)
            edges = cv2.matchTemplate(cv2.Sobel(gray, cv2.CV_32F, 1, 0), sides, cv2.TM_CCOEFF_NORMED)
            if np.any((peaks >= .80) & (edges >= .60)):
                seen += 1
                if seen == 2:
                    return True
        return False

    def _samples(self, scan: Frame, radius: int) -> Iterator[Frame]:
        x0, y0 = scan.min(axis=(0, 1)).tolist()
        x1, y1 = scan.max(axis=(0, 1)).tolist()
        used: list[tuple[float, float]] = []
        for tile, origin in zip(self._tiles, self._origins):
            h, w = tile.shape[:2]
            ox, oy = origin
            if x0 < ox or y0 < oy or x1 >= ox+w*self._scale or y1 >= oy+h*self._scale:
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
