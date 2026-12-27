"""Calibrate vertical parallax from visible cliff tops on a registered planar scan."""
from __future__ import annotations

from collections.abc import Iterator

import cv2
import numpy as np

from maapetit.agent.img_types import Frame


def _cliff_tops(image: Frame, terrain: Frame, cell: int) -> Iterator[tuple[float, float]]:
    # Only long, level south-facing drops expose an unambiguous lit→dark lip.
    # Pitch predicts the search band, never the displacement of a saved point.
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    for row, face in enumerate(terrain[:-1] - terrain[1:]):
        columns = np.flatnonzero((face > .4) & np.isfinite(face))
        for run in np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1):
            if len(run) < 4:
                continue
            levels = terrain[row, run]
            if np.ptp(levels) > .2:
                continue
            level = float(np.median(levels))
            if not .35 < level <= 5.:
                continue
            x0, x1 = run[0] * cell + cell // 3, (run[-1]+1)*cell - cell//3
            y = (row + 1) * cell
            estimate = max(0., level * 1.4 - .6) * cell
            start, end = round(y-estimate-cell), round(y-estimate+cell)
            if start < 0 or end > len(gray):
                continue
            profile = np.median(gray[start:end, x0:x1], axis=1)
            edge = np.convolve(-np.gradient(profile), [.2, .6, .2], 'same')
            index = int(np.argmax(edge))
            if 0 < index < len(edge)-1 and edge[index] >= 16:
                yield level, (y-start-index)/cell


class ScanRelief:
    """One monotone column mapping shared by pixels, anchors and inverse matching."""

    def __init__(self, offsets: Frame, cell: int) -> None:
        self._offsets = offsets
        self._cell = cell
        self._rows = np.arange(offsets.shape[0], dtype=np.float64) * cell

    @classmethod
    def measure(cls, image: Frame, terrain: Frame, cell: int) -> ScanRelief | None:
        if image.shape[:2] != (terrain.shape[0] * cell, terrain.shape[1] * cell):
            return None
        samples = np.asarray(list(_cliff_tops(image, terrain.astype(np.float32), cell)))
        if len(samples) < 6 or np.ptp(samples[:, 0]) < 1.1:
            return None
        height, shift = samples.T
        slope, bias = np.polyfit(height, shift, 1)
        inliers = np.abs(height * slope + bias - shift) < .4
        if inliers.mean() < .75 or np.ptp(height[inliers]) < 1.1:
            return None
        slope, bias = np.polyfit(height[inliers], shift[inliers], 1)
        if not 1.0 <= slope <= 1.8 or not -1.1 <= bias <= .1:
            return None
        # Use the high side of a tile boundary. A hidden north face cannot
        # fold the image over itself, and a south face must retain some depth.
        levels = np.where(np.isfinite(terrain), terrain, 0.).astype(np.float32)
        nodes = cv2.dilate(np.pad(levels, ((0, 1), (0, 1))), np.ones((2, 2), np.uint8))
        delta = np.clip(nodes * slope + bias, 0., min(7., max(shift[inliers])))
        delta = cv2.GaussianBlur(delta, (7, 1), 1.15)
        delta[[0, -1]] = 0.
        # Ease into the high ground from the north. Clipping the upper side
        # alone would stretch treetops and shift the cliff we just measured.
        for row in range(len(delta)-2, 0, -1):
            np.maximum(delta[row], delta[row+1] - .32, out=delta[row])
        for row in range(1, len(delta)):
            delta[row] = np.clip(delta[row], delta[row-1] - .6, delta[row-1] + .32)
        distance_to_edge = np.arange(len(delta)-1, -1, -1)[:, None]
        np.minimum(delta, distance_to_edge * .6, out=delta)
        return cls(np.rint(delta * cell).astype(np.int16), cell)

    def describe(self) -> list[list[int]]:
        return [list(map(int, row)) for row in self._offsets]

    @classmethod
    def restore(cls, data: object, size: tuple[int, int], cell: int) -> ScanRelief:
        w, h = size
        offsets = np.asarray(data, dtype=np.float64)
        if (max(size) > 4096 or w % cell or h % cell or offsets.shape != (h//cell+1, w//cell+1)
                or not np.isfinite(offsets).all() or offsets.min() < 0 or offsets.max() > 7*cell
                or offsets[[0, -1]].any() or np.diff(offsets, axis=0).max() >= cell):
            raise ValueError("Invalid scan relief")
        return cls(offsets, cell)

    def _profile(self, x: float) -> Frame:
        pos = max(0., min(x / self._cell, self._offsets.shape[1]-1))
        left = min(int(pos), self._offsets.shape[1]-2)
        t = pos - left
        return self._rows - (1.-t) * self._offsets[:, left] - t * self._offsets[:, left+1]

    def project(self, x: float, y: float, *, inverse: bool = False) -> float:
        if y <= 0 or y >= self._rows[-1]:
            return y
        profile = self._profile(x)
        return float(np.interp(y, self._rows, profile) if inverse else np.interp(y, profile, self._rows))

    def warp(self, image: Frame, *, inverse: bool = False) -> Frame:
        # Tile the sampling grids to keep temporary memory bounded at 4096².
        h, w = image.shape[:2]
        result = np.empty_like(image)
        rows = np.arange(h)
        for start in range(0, w, 128):
            columns = np.arange(start, min(w, start+128), dtype=np.float32)
            ys = np.empty((h, len(columns)), np.float32)
            for i, x in enumerate(columns):
                profile = self._profile(float(x))
                ys[:, i] = np.interp(rows, profile, self._rows) if inverse else np.interp(rows, self._rows, profile)
            xs = np.broadcast_to(columns, ys.shape).copy()
            result[:, start:start+128] = cv2.remap(image, xs, ys, cv2.INTER_LINEAR)
        return result
