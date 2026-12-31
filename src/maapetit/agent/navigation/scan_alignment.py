"""Register a spherical island scan to a known world grid using the beach ring.

No load-grid overlay is needed. Insufficient coverage, implausible scale or a
different island must leave the source image and its coordinate system intact.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_water import open_water
from ._scan_coast import fit_coast
from ._scan_grid import check_grid
from ._scan_relief import ScanRelief


class ScanRegistrationError(ValueError):
    """Publishing a scan would invalidate existing map coordinates."""


def verify_grid(
    plane: Frame, previous: Frame, beach: MaskBool, terrain: Frame, log_fn: Callable[[str], None] | None,
) -> dict[str, float | str]:
    check, conflict = check_grid(plane, previous, np.isfinite(terrain) & ~beach)
    if log_fn:
        error = f"，中位偏差 {check['grid_error']} 格" if check["grid_samples"] else ""
        log_fn(f"区域负荷网格交叉复核：{check['grid_samples']} 个独立区块{error}。")
    if conflict:
        raise ScanRegistrationError("GridAlignmentConflict")
    return check


@dataclass(frozen=True, slots=True)
class ScanAlignment:
    """Register the camera plane first, then apply the same relief to every point."""

    _to_map: Frame
    _scan_size: tuple[int, int]
    _map_size: tuple[int, int]
    _iou: float
    cell_px: int
    _relief: ScanRelief | None = None
    _coast: dict[str, float | str] | None = None

    @property
    def supports_grid(self) -> bool:
        return self._coast is not None and self._coast.get("grid_supported") is True

    def from_grid(self, old_cell: int) -> ScanAlignment:
        """Migrate square grid pixels by cell size alone, without applying camera relief."""
        return self._grid_scale(old_cell, self.cell_px)

    def to_grid(self, new_cell: int) -> ScanAlignment:
        return self._grid_scale(self.cell_px, new_cell)

    def _grid_scale(self, source: int, target: int) -> ScanAlignment:
        width, height = (side // self.cell_px for side in self._map_size)
        return ScanAlignment(np.eye(2, 3) * (target / source), (width * source, height * source),
                             (width * target, height * target), 1., target)

    @classmethod
    def fit(
        cls, image: Frame, beach: MaskBool, *, cell_px: int | None = None, terrain: Frame | None = None,
        log_fn: Callable[[str], None] | None = None, south: Frame | None = None,
        grid_reference: Frame | None = None,
    ) -> ScanAlignment | None:
        if image.ndim != 3 or beach.ndim != 2 or min(beach.shape) < 32 or max(beach.shape) > 512:
            return None
        h, w = image.shape[:2]
        gh, gw = beach.shape
        if min(w, h) < 320 or not 0.04 < float(np.mean(beach > 0)) < 0.48:
            return None
        band = None
        if south is not None and south.shape[1:] == image.shape[1:]:
            gx, gy = gw*3, gh*3
            xs, ys = np.meshgrid(np.arange(gx), np.arange((gy+7)//8))
            # Same sample centres and world scale as fit_coast, even after cropping.
            points = np.dstack(((xs+.5)*w/gx-.5, (ys+.5)*h/gy-.5)).astype(np.float32)
            band = open_water(cv2.remap(south, points[:, :, 0], points[:, :, 1], cv2.INTER_NEAREST))
        coast = fit_coast(image, beach, terrain, log_fn=log_fn, south=band)
        if coast is None:
            return None
        matrix = coast.matrix.copy()
        size = (gw * 3, gh * 3)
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
        diagnostics = dict(coast.diagnostics)
        if terrain is not None and terrain.shape == beach.shape:
            plane = cv2.warpAffine(image, affine, size)
            if grid_reference is not None:
                # The old square grid still contains camera parallax. Compare
                # the same surface before attempting any elevation correction.
                diagnostics.update(verify_grid(plane, grid_reference, beach, terrain, log_fn))
            relief = ScanRelief.measure(plane, terrain, cell)
        return cls(affine, (w, h), size, coast.beach_iou, cell, relief, diagnostics)

    def describe(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "method": "beach_affine_v1", "to_map": self._to_map.tolist(), "source": list(self._scan_size),
            "size": list(self._map_size), "cell_px": self.cell_px, "beach_iou": round(self._iou, 4),
        }
        if self._relief is not None:
            result.update(method="beach_relief_v2", relief_px=self._relief.describe())
        if self._coast:
            result["coast"] = dict(self._coast)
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
            return cls(mat, (w, h), (width, height), float(info["beach_iou"]), cell, relief,
                       info["coast"] if isinstance(info.get("coast"), dict) else None)
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def render(self, image: Frame) -> Frame:
        if image.shape[:2] != self._scan_size[::-1]:
            raise ValueError("Mismatched scan size")
        plane = cv2.warpAffine(image, self._to_map, self._map_size, flags=cv2.INTER_LINEAR)
        return self._relief.warp(plane) if self._relief else plane

    def camera_plane(self, canvas: Frame) -> Frame:
        return self._relief.warp(canvas, inverse=True) if self._relief else canvas

    def restore_scan(self, gray: Frame) -> Frame:
        plane = self.camera_plane(gray)
        return cv2.warpAffine(plane, self._to_map, self._scan_size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)

    def surface(self, x: float, y: float, *, inverse: bool = False) -> tuple[float, float]:
        """Convert between the registered camera plane and the navigation grid."""
        return self._relief.surface(x, y, inverse=inverse) if self._relief else (x, y)

    def to_map(self, x: float, y: float) -> tuple[float, float]:
        u, v = self._to_map @ np.array((x, y, 1.))
        return self.surface(float(u), float(v))

    def to_scan(self, point: tuple[float, float] | None) -> tuple[float, float] | None:
        if point is None:
            return None
        x, y = cv2.invertAffineTransform(self._to_map) @ np.array((*self.surface(*point, inverse=True), 1.))
        return float(x), float(y)

    def scan_window(self, x: int, y: int, radius: int) -> Frame:
        """Pixel coordinates in the original mosaic for a registered square."""
        axis = np.arange(-radius, radius, dtype=np.float32)
        return self._scan_pixels(axis + x, axis + y)

    def sample_south(self, south: Frame, top: int, end: int) -> Frame | None:
        if south.shape[1:] != (self._scan_size[0], 3) or top >= end:
            return None
        pixels = self._scan_pixels(np.arange(self._map_size[0], dtype=np.float32),
                                   np.arange(top, end, dtype=np.float32))
        return cv2.remap(south, pixels[:, :, 0], pixels[:, :, 1].astype(np.float32)-self._scan_size[1], cv2.INTER_NEAREST)

    def _scan_pixels(self, columns: Frame, rows: Frame) -> Frame:
        xs, ys = np.meshgrid(columns, rows)
        if self._relief:
            ys = self._relief.sample_rows(columns, rows)
        return cv2.transform(np.dstack((xs, ys)), cv2.invertAffineTransform(self._to_map))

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
