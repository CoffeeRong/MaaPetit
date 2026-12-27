"""Register a spherical island scan to a known world grid using the beach ring.

No load-grid overlay is needed. Insufficient coverage, implausible scale or a
different island must leave the source image and its coordinate system intact.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool, U8Array
from ._scan_relief import ScanRelief


def _overlap(source: U8Array, reference: U8Array, matrix: Frame) -> float:
    mask = cv2.warpAffine(
        source, matrix, (reference.shape[1], reference.shape[0]),
        flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
    ) > 0
    return float(np.count_nonzero(mask & (reference > 0))) / max(1, np.count_nonzero(mask | (reference > 0)))


def _beach_mask(image: Frame) -> U8Array | None:
    hue, sat, value = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    sand = ((hue >= 15) & (hue <= 29) & (sat >= 75) & (sat <= 195) & (value >= 105))
    width = min(15, max(3, round(min(sand.shape) / 500) * 2 + 1))
    mask = cv2.morphologyEx(sand.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((width, width), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    _, _, w, h, area = stats[biggest]
    if w < image.shape[1] * 0.60 or h < image.shape[0] * 0.60 or not 0.045 < area / mask.size < 0.48:
        return None
    return (labels == biggest).astype(np.uint8)


def _fit(scan: U8Array, reference: U8Array) -> tuple[Frame, float] | None:
    """Both masks use the same bounded working resolution. Return world→scan."""
    x, y, w, h = cv2.boundingRect(reference)
    u, v, a, b = cv2.boundingRect(scan)
    if w == 0 or h == 0:
        return None
    matrix: Frame = np.array([[a / w, 0., u - x * a / w], [0., b / h, v - y * b / h]], dtype=np.float32)
    try:
        for sigma in (14., 5., 2.5):
            _, matrix = cv2.findTransformECC(
                cv2.GaussianBlur(reference.astype(np.float32), (0, 0), sigma),
                cv2.GaussianBlur(scan.astype(np.float32), (0, 0), sigma),
                matrix, cv2.MOTION_AFFINE,
                (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 60, 1e-5),
            )
    except cv2.error:
        return None
    if (not np.isfinite(matrix).all() or not 0.70 <= matrix[0, 0] <= 1.45
            or not 0.70 <= matrix[1, 1] <= 1.45 or np.max(np.abs(matrix[[0, 1], [1, 0]])) > 0.12):
        return None
    iou = _overlap(scan, reference, matrix)
    if iou < 0.70:
        return None
    # A single matching shore is not enough to extrapolate across the island.
    ah, aw = reference.shape
    registered = cv2.warpAffine(scan, matrix, (aw, ah), flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
    for region in ((slice(None, ah//2), slice(None)), (slice(ah//2, None), slice(None)),
                   (slice(None), slice(None, aw//2)), (slice(None), slice(aw//2, None))):
        part = reference[region]
        if part.sum() < 100 or np.count_nonzero((part > 0) & (registered[region] > 0)) / part.sum() < 0.67:
            return None
    return matrix.astype(np.float64), iou


@dataclass(frozen=True, slots=True)
class ScanAlignment:
    """Register the camera plane first, then apply the same relief to every point."""

    _to_map: Frame
    _scan_size: tuple[int, int]
    _map_size: tuple[int, int]
    _iou: float
    cell_px: int
    _relief: ScanRelief | None = None

    @classmethod
    def fit(
        cls, image: Frame, beach: MaskBool, *, cell_px: int | None = None, terrain: Frame | None = None,
    ) -> ScanAlignment | None:
        if image.ndim != 3 or beach.ndim != 2 or min(beach.shape) < 32 or max(beach.shape) > 512:
            return None
        h, w = image.shape[:2]
        gh, gw = beach.shape
        if min(w, h) < 320 or not 0.04 < float(np.mean(beach > 0)) < 0.48:
            return None
        raw = _beach_mask(image)
        if raw is None:
            return None
        size = (gw * 3, gh * 3)
        ref = cv2.resize((beach > 0).astype(np.uint8), size, interpolation=cv2.INTER_NEAREST)
        obs = cv2.resize(raw, size, interpolation=cv2.INTER_NEAREST)
        fit = _fit(obs.astype(np.uint8, copy=False), ref.astype(np.uint8, copy=False))
        if fit is None:
            return None
        matrix, iou = fit
        matrix[0] *= w / size[0]
        matrix[1] *= h / size[1]
        # Keep the 16 px / 0.6 m calibration for native resolution scans.
        # Smaller captures have a correspondingly smaller grid and never
        # allocate an image larger than 4096 per side.
        cell = cell_px or (16 if matrix[0, 0] * 3 >= 8.4 and max(gh, gw) <= 256 else 8)
        if not 4 <= cell <= 16 or max(gh, gw) * cell > 4096:
            return None
        matrix[:, :2] = matrix[:, :2] * (3 / cell)
        if not 0.50 <= matrix[0, 0] <= 1.5 or not 0.50 <= matrix[1, 1] <= 1.60:
            return None
        affine = cv2.invertAffineTransform(matrix)
        size = gw * cell, gh * cell
        relief = None
        if terrain is not None and terrain.shape == beach.shape:
            relief = ScanRelief.measure(cv2.warpAffine(image, affine, size), terrain, cell)
        return cls(affine, (w, h), size, iou, cell, relief)

    def describe(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "method": "beach_affine_v1", "to_map": self._to_map.tolist(), "source": list(self._scan_size),
            "size": list(self._map_size), "cell_px": self.cell_px, "beach_iou": round(self._iou, 4),
        }
        if self._relief is not None:
            result.update(method="beach_relief_v2", relief_px=self._relief.describe())
        return result

    @classmethod
    def restore(cls, meta: dict[str, Any], width: int, height: int) -> ScanAlignment | None:
        info = meta.get("scan_alignment")
        if not isinstance(info, dict) or info.get("method") not in ("beach_affine_v1", "beach_relief_v2"):
            return None
        try:
            w, h = info["source"]
            cell = int(info["cell_px"])
            mat = np.asarray(info["to_map"], dtype=np.float64)
            if (info["size"] != [width, height] or not 4 <= cell <= 16 or type(w) is not int or type(h) is not int
                    or not 0 < w <= min(width * 2, 8192) or not 0 < h <= min(height * 2, 8192)
                    or mat.shape != (2, 3) or not np.isfinite(mat).all()
                    or not 0.25 <= np.linalg.det(mat[:, :2]) <= 4.1):
                return None
            relief = None
            if info["method"] == "beach_relief_v2":
                relief = ScanRelief.restore(info["relief_px"], (width, height), cell)
            return cls(mat, (w, h), (width, height), float(info["beach_iou"]), cell, relief)
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def render(self, image: Frame) -> Frame:
        if image.shape[:2] != self._scan_size[::-1]:
            raise ValueError("Mismatched scan size")
        plane = cv2.warpAffine(image, self._to_map, self._map_size, flags=cv2.INTER_LINEAR)
        return self._relief.warp(plane) if self._relief else plane

    def restore_scan(self, gray: Frame) -> Frame:
        plane = self._relief.warp(gray, inverse=True) if self._relief else gray
        return cv2.warpAffine(plane, self._to_map, self._scan_size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)

    def surface(self, x: float, y: float, *, inverse: bool = False) -> tuple[float, float]:
        """Convert between the registered camera plane and the navigation grid."""
        return x, self._relief.project(x, y, inverse=inverse) if self._relief else y

    def to_map(self, x: float, y: float) -> tuple[float, float]:
        u, v = self._to_map @ np.array((x, y, 1.))
        return self.surface(float(u), float(v))

    def to_scan(self, point: tuple[float, float] | None) -> tuple[float, float] | None:
        if point is None:
            return None
        x, y = cv2.invertAffineTransform(self._to_map) @ np.array((*self.surface(*point, inverse=True), 1.))
        return float(x), float(y)

    def map_delta(self, dx: float, dy: float) -> tuple[float, float]:
        """A viewport offset has no origin translation, even on a padded canvas."""
        x, y = self._to_map[:, :2] @ np.array((dx, dy))
        return float(x), float(y)

    def scan_delta(self, dx: float, dy: float) -> tuple[float, float]:
        x, y = np.linalg.solve(self._to_map[:, :2], np.array((dx, dy)))
        return float(x), float(y)

    def map_transform(self, matrix: Frame) -> Frame:
        return self._to_map @ np.vstack([matrix[:2, :3], (0., 0., 1.)])

    def box(self, box: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        x, y, w, h = box
        # A wide exclusion can cross higher terrain between its corners.
        steps = min(1024, max(1, math.ceil(w / self.cell_px))) if self._relief else 1
        corners = np.array([self.to_map(u, v) for u in np.linspace(x, x+w, steps+1) for v in (y, y+h)])
        a, b = np.maximum(np.floor(corners.min(axis=0)), 0).astype(int)
        c, d = np.minimum(np.ceil(corners.max(axis=0)), self._map_size).astype(int)
        return int(a), int(b), max(0, int(c-a)), max(0, int(d-b))

    def includes(self, x: float, y: float) -> bool:
        return math.isfinite(x) and math.isfinite(y) and 0 <= x < self._map_size[0] and 0 <= y < self._map_size[1]
