"""Calibrate vertical parallax from visible cliff tops on a registered planar scan."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from ._scan_crowns import scan_crowns


def _cliff_tops(gray: Frame, terrain: Frame, cell: int) -> Iterator[tuple[float, float]]:
    # Only long, level south-facing drops expose an unambiguous lit→dark lip.
    # Pitch predicts the search band, never the displacement of a saved point.
    last = np.full(terrain.shape[1], -cell, dtype=int)
    for row, face in enumerate(terrain[:-1] - terrain[1:]):
        columns = np.flatnonzero((face > .4) & np.isfinite(face))
        for run in np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1):
            if len(run) < 4:
                continue
            levels = terrain[row, run]
            if np.ptp(levels) > .2:
                continue
            level = float(np.median(levels))
            if not .35 < level <= 7.:
                continue
            x0, x1 = run[0] * cell + cell // 3, (run[-1]+1)*cell - cell//3
            y = (row + 1) * cell
            estimate = min(7., max(0., level * 1.4 - .6)) * cell
            radius = max(1., level * .30) * cell
            start, end = round(y-estimate-radius), round(y-estimate+radius)
            if start < 0 or end > len(gray):
                continue
            profile = np.median(gray[start:end, x0:x1], axis=1)
            edge = np.convolve(-np.gradient(profile), [.2, .6, .2], 'same')
            index = int(np.argmax(edge))
            observed = start + index
            if (0 < index < len(edge)-1 and edge[index] >= 16
                    and np.all(observed - last[run] > max(1, cell//8))):
                # Stacked ledges can see the same image edge in two
                # overlapping windows. Count each visible lip only once.
                last[run] = observed
                yield level, (y-observed)/cell


_Fit = tuple[float, float, float]


def _fit_cliffs(channel: Frame, terrain: Frame, cell: int) -> _Fit | None:
    samples = np.asarray(list(_cliff_tops(channel, terrain, cell)))
    if len(samples) < 6 or np.ptp(samples[:, 0]) < 1.1:
        return None
    height, shift = samples.T
    slope, bias = np.polyfit(height, shift, 1)
    # Perspective error grows with elevation. Keep a sub-cell bound and
    # require a second independently observed level even at maximum zoom.
    tolerance = np.clip(height * .15, .4, .85)
    inliers = np.abs(height * slope + bias - shift) < tolerance
    if inliers.mean() < .75 or np.ptp(height[inliers]) < 1.1:
        return None
    slope, bias = np.polyfit(height[inliers], shift[inliers], 1)
    if bias > .1:
        # Camera relief is zero at ground level. A free offset determined
        # by a single low ledge must also support a zero-intercept fit.
        bias = 0.
        slope = np.dot(height[inliers], shift[inliers]) / np.dot(height[inliers], height[inliers])
        if np.any(np.abs((height*slope - shift)[inliers]) >= tolerance[inliers]):
            return None
    if not 1.0 <= slope <= 1.8 or not -1.1 <= bias <= .1:
        return None
    return float(slope), float(bias), min(7., float(max(shift[inliers])))


def _measure_cliffs(image: Frame, terrain: Frame, cell: int) -> _Fit | None:
    fit = _fit_cliffs(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), terrain, cell)
    if fit is not None:
        return fit
    # A grass lip and its brown face can be nearly isoluminant. Require two
    # independently fitted profiles to agree over the entire visible relief.
    green = image[:, :, 1]
    brightness = _fit_cliffs(green, terrain, cell)
    if brightness is None:
        return None
    chroma = _fit_cliffs(green.astype(np.int16) - image[:, :, 2], terrain, cell)
    if chroma is None:
        return None
    for level in (.35, 5.):
        if abs((brightness[0] - chroma[0]) * level + brightness[1] - chroma[1]) > .35:
            return None
    return chroma


def _bound_slopes(delta: Frame) -> None:
    # Ease into high ground from the north. Keep the projection monotone
    # and sharp south-facing drops visible, including at the outer edges.
    for row in range(len(delta)-2, 0, -1):
        np.maximum(delta[row], delta[row+1] - .32, out=delta[row])
    for row in range(1, len(delta)):
        delta[row] = np.clip(delta[row], delta[row-1] - .6, delta[row-1] + .32)
    distance_to_edge = np.arange(len(delta)-1, -1, -1)[:, None]
    np.minimum(delta, distance_to_edge * .6, out=delta)


def _protect_crowns(image: Frame, delta: Frame, cell: int) -> None:
    """Keep the base of a rising crown anchored and ease the slope in above it."""
    crowns, _ = scan_crowns(image, image.max(axis=2) > 6, cell / 10., planar=True)
    rows = np.arange(len(delta))
    columns = np.arange(delta.shape[1])
    terrain = delta.copy()
    surface = rows[:, None] - terrain
    for crown in crowns:
        x, y, w, h = crown.box
        center = (x + .5 * w) / cell
        top, foot = y / cell, (y + h) / cell
        # Invert the unmodified terrain surface, so the result does not
        # depend on which of two neighbouring trees was detected first.
        start, end = np.interp([top, foot], surface[:, round(center)], rows)
        if end - start <= 1.12 * (foot - top):
            continue
        # Extend the base offset over the crown, tapering across its sides.
        # Never lower an observed cliff top or move the boundary of the scan.
        shift = end - foot
        band = slice(max(1, int(top + shift)), min(len(delta)-1, int(np.ceil(end))+1))
        taper = np.clip((.5*w/cell + 2 - abs(columns - center)) / 1.5, 0., 1.)
        anchored = terrain[band] + taper * (shift - terrain[band])
        np.maximum(delta[band], anchored, out=delta[band])
    _bound_slopes(delta)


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
        fit = _measure_cliffs(image, terrain.astype(np.float32), cell)
        if fit is None:
            return None
        slope, bias, cap = fit
        # Use the high side of a tile boundary. A hidden north face cannot
        # fold the image over itself, and a south face must retain some depth.
        levels = np.where(np.isfinite(terrain), terrain, 0.).astype(np.float32)
        nodes = cv2.dilate(np.pad(levels, ((0, 1), (0, 1))), np.ones((2, 2), np.uint8))
        delta = np.clip(nodes * slope + bias, 0., cap)
        delta = cv2.GaussianBlur(delta, (7, 1), 1.15)
        delta[[0, -1]] = 0.
        _bound_slopes(delta)
        _protect_crowns(image, delta, cell)
        return cls(np.rint(delta * cell).astype(np.int16), cell)

    @classmethod
    def from_grid(cls, meta: dict[str, Any], canvas: Frame) -> ScanRelief | None:
        if "grid_relief_px" not in meta:
            return None
        unit = int(meta["tile_px"])
        return cls.restore(meta["grid_relief_px"], (canvas.shape[1], canvas.shape[0]), unit)

    def describe(self) -> list[list[int]]:
        return [list(map(int, row)) for row in self._offsets]

    @classmethod
    def restore(cls, data: object, size: tuple[int, int], cell: int) -> ScanRelief:
        w, h = size
        offsets = np.asarray(data, dtype=np.float64)
        if (not 1 <= cell <= 64 or min(size) < cell or max(size) > 4096 or w % cell or h % cell
                or offsets.shape != (h//cell+1, w//cell+1)
                or not np.isfinite(offsets).all() or offsets.min() < 0 or offsets.max() > 7*cell
                or offsets[[0, -1]].any() or np.diff(offsets, axis=0).max() >= cell):
            raise ValueError("Invalid scan relief")
        return cls(offsets, cell)

    def _profile(self, x: float) -> Frame:
        pos = max(0., min(x / self._cell, self._offsets.shape[1]-1))
        left = min(int(pos), self._offsets.shape[1]-2)
        t = pos - left
        return self._rows - (1.-t) * self._offsets[:, left] - t * self._offsets[:, left+1]

    def surface(self, x: float, y: float, *, inverse: bool = False) -> tuple[float, float]:
        return x, self.project(x, y, inverse=inverse)

    def project(self, x: float, y: float, *, inverse: bool = False) -> float:
        if y <= 0 or y >= self._rows[-1]:
            return y
        profile = self._profile(x)
        return float(np.interp(y, self._rows, profile) if inverse else np.interp(y, profile, self._rows))

    def sample_rows(self, columns: Frame, rows: Frame, *, inverse: bool = False) -> Frame:
        ys = np.empty((len(rows), len(columns)), np.float32)
        for i, x in enumerate(columns):
            profile = self._profile(float(x))
            ys[:, i] = np.interp(rows, profile, self._rows) if inverse else np.interp(rows, self._rows, profile)
        return ys

    def warp(self, image: Frame, *, inverse: bool = False) -> Frame:
        # Tile the sampling grids to keep temporary memory bounded at 4096².
        h, w = image.shape[:2]
        result = np.empty_like(image)
        rows = np.arange(h)
        for start in range(0, w, 128):
            columns = np.arange(start, min(w, start+128), dtype=np.float32)
            ys = self.sample_rows(columns, rows, inverse=inverse)
            xs = np.broadcast_to(columns, ys.shape).copy()
            result[:, start:start+128] = cv2.remap(image, xs, ys, cv2.INTER_LINEAR)
        return result
