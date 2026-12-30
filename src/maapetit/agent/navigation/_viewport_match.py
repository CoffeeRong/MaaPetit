"""Locate an already rectified viewport at native sampling density."""
from __future__ import annotations

from collections.abc import Callable
import math
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_reg import _dynamic_label_mask, _highpass_map_feature, _ncc_2d
from .flat_map import ChunkGrid
from .map_rectify import transform_points


def _quarter(image: Frame) -> Frame:
    return cv2.resize(image, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)


class PlaneSearch:
    """Search globally, then measure the original visible pixels at the unique peak."""

    def __init__(self, gray: Frame) -> None:
        self._detail = _highpass_map_feature(gray, as_uint8=False)
        self._safe = cv2.erode((gray > 4).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
        self._detail[~self._safe] = 0.
        self._small = _quarter(self._detail)

    def _peak(self, template: Frame) -> tuple[int, int] | None:
        h, w = template.shape
        if h > self._detail.shape[0] or w > self._detail.shape[1]:
            return None
        coarse = _quarter(template)
        scores = cv2.matchTemplate(self._small, coarse, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (x, y) = cv2.minMaxLoc(scores)
        radius = max(3, round(.08 * min(coarse.shape)))
        scores[max(0, y-radius):y+radius+1, max(0, x-radius):x+radius+1] = -1.
        # A position hint cannot distinguish identical orchards on different sides of an island.
        if peak < .35 or peak - scores.max() < .08:
            return None
        u, v = x * 4, y * 4
        x0, y0 = max(0, u-7), max(0, v-7)
        region = self._detail[y0:v+h+8, x0:u+w+8]
        _, _, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
        return x0 + dx, y0 + dy

    def locate(
        self, strip: Frame, valid: MaskBool | None, player_mask_fn: Callable[[Frame], Frame | None] | None,
        min_conf: float,
    ) -> tuple[int, int, float] | None:
        h, w = strip.shape[:2]
        if h < 40 or w < 48:
            return None
        visible = ~_dynamic_label_mask(strip)
        if valid is not None:
            visible &= valid
        if player_mask_fn is not None and (player := player_mask_fn(strip)) is not None:
            visible &= player == 0
        # Trim the vignette and the perspective border before correlating.
        x, y = round(w * .12), round(h * .10)
        template = _highpass_map_feature(strip, as_uint8=False)[y:h-y, x:w-x]
        keep = visible[y:h-y, x:w-x]
        required = max(256, round(.25 * w * h))
        if np.count_nonzero(keep) < required or template[keep].std() < .06:
            return None
        template[~keep] = 0.
        peak = self._peak(template)
        if peak is None:
            return None
        u, v = peak
        rows, cols = template.shape
        keep &= self._safe[v:v+rows, u:u+cols]
        if np.count_nonzero(keep) < required:
            return None
        score = _ncc_2d(template, self._detail[v:v+rows, u:u+cols], keep)
        return (u-x, v-y, min(1., score)) if score >= min_conf else None


def _camera_plane(
    gray: Frame, grid: ChunkGrid, unit: int, bounds: tuple[int, int],
) -> tuple[Frame, tuple[int, int]] | None:
    """Undo the piecewise square display warp in bands, without a full-size coordinate mesh."""
    def axis(knots: tuple[float, ...], extent: int) -> tuple[int, Frame]:
        start = max(0, math.ceil(knots[0]))
        end = min(extent, math.ceil(knots[-1]))
        pixels = np.arange(len(knots)) * grid.chunk_size * unit
        return start, np.interp(np.arange(start, end), knots, pixels).astype(np.float32)

    ox, xs = axis(grid.x_lines, bounds[0])
    oy, ys = axis(grid.y_lines, bounds[1])
    if min(len(xs), len(ys)) < 64:
        return None
    plane = np.empty((len(ys), len(xs)), np.uint8)
    for y in range(0, len(ys), 128):
        uv = np.meshgrid(xs, ys[y:y+128])
        cv2.remap(gray, uv[0], uv[1], cv2.INTER_LINEAR, dst=plane[y:y+128])
    return plane, (ox, oy)


class GridViewport:
    """One camera calibration and one inverse grid per loaded region-load map."""

    def __init__(
        self, grid: ChunkGrid, unit: int, camera: Frame, plane: Frame, offset: tuple[int, int],
        window: tuple[int, int], scale: float,
    ) -> None:
        self._grid, self._unit = grid, unit
        self._camera, self._window, self._scale = camera, window, scale
        self._size = (round(window[0]*scale), round(window[1]*scale))
        self._offset = offset
        self._shape = plane.shape
        self._search = PlaneSearch(plane)

    @classmethod
    def prepare(
        cls, gray: Frame, meta: dict[str, Any], roi: tuple[int, int, int, int], horizontal_scale: float,
    ) -> GridViewport | None:
        grid = ChunkGrid.from_canvas(meta, gray.shape[1], gray.shape[0])
        if grid is None:
            return None
        x, y, w, h = roi
        if not 48 <= w <= 3200 or not 40 <= h <= 720:
            return None
        try:
            k = float(meta["stitch"]["projection_slope"])
            scale = float(meta.get("scale", 1.))
            # Older scans recorded the slope alone. Their 720p crop covered rows 69..569.
            cx, cy = meta.get("camera_center", (640. / horizontal_scale, 319.))
            cx, cy = float(cx) - x, float(cy) - y
            if (not 0 <= k <= .0004 or not .25 <= scale <= 1. or not .25*w < cx < .75*w or not 0 < cy < h):
                return None
            bw, bh = meta.get("grid_source_size", (4096, 4096))
            if not 64 <= bw <= 4096 or not 64 <= bh <= 4096:
                return None
            unit = int(float(meta["tile_px"]))
            native = _camera_plane(gray, grid, unit, (int(bw), int(bh)))
        except (TypeError, ValueError, OverflowError, KeyError):
            return None
        if native is None:
            return None
        # Inverse of the grid-line rectifier used during capture. The camera
        # origin is local to the viewport, not the centre of the stitched map.
        center = np.array([[1., 0., -cx], [0., 1., -cy], [0., 0., 1.]])
        project = np.array([[1., 0., 0.], [0., 1., 0.], [0., k, 1.]])
        camera = np.diag([scale, scale, 1.]) @ np.linalg.inv(center) @ project @ center
        return cls(grid, unit, camera, *native, (w, h), scale)

    @property
    def cell_px(self) -> int:
        return self._unit

    def includes(self, x: float, y: float) -> bool:
        w, h = self._grid.rectified_size(self._unit)
        return 0 <= x < w and 0 <= y < h

    def registered(self, meta: dict[str, Any]) -> bool:
        """Size alone cannot authorize skipping the identity search at minimum zoom."""
        world, source = meta.get("world_grid"), meta.get("game_cache")
        score = meta["chunk_grid"].get("world_score")
        return bool(isinstance(score, (float, int)) and math.isfinite(score) and score > .25
                    and isinstance(world, dict) and isinstance(source, dict) and source.get("snapshot_version") == 2
                    and source.get("snapshot") and world.get("width") == self._grid.cells_x
                    and world.get("height") == self._grid.cells_y)

    def reprobe(
        self, target: tuple[float, float], viewport: tuple[float, float] | None,
    ) -> tuple[tuple[float, float], tuple[int, int]]:
        """Return a drag in the camera's pixels, even when the grid was saved at another resolution."""
        w, h = self._window
        if viewport is None:
            cx, cy = self._grid.cells_x * .5, self._grid.cells_y * .5
        else:
            cx, cy = (viewport[0]+w*.5)/self._unit, (viewport[1]+h*.5)/self._unit
        u, v = self._grid.cell_to_pixel(cx, cy)
        x, y = self._grid.cell_to_pixel(target[0]/self._unit, target[1]/self._unit)
        return ((x-u)/self._scale, (y-v)/self._scale), self._window

    def project(
        self, strip: Frame, points: Frame, padding: tuple[float, float],
        player_mask_fn: Callable[[Frame], Frame | None] | None, min_conf: float,
    ) -> tuple[Frame, float] | None:
        h, w = strip.shape[:2]
        dx, dy = (max(0, round(v)) for v in padding)
        px, py = points[0]
        if not (dx <= px < w-dx and dy <= py < h-dy and np.isfinite(points).all()):
            return None
        observed = np.zeros((h, w), np.uint8)
        observed[dy:h-dy, dx:w-dx] = 1
        patch = cv2.warpPerspective(strip, self._camera, self._size, flags=cv2.INTER_CUBIC)
        mask = cv2.warpPerspective(observed, self._camera, self._size, flags=cv2.INTER_NEAREST)
        found = self._search.locate(patch, mask > 0, player_mask_fn, min_conf)
        if found is None:
            return None
        x, y, score = found
        native = transform_points(points, self._camera) + (x, y)
        rows, cols = self._shape
        if not (0 <= native[0, 0] < cols and 0 <= native[0, 1] < rows):
            return None
        mapped = [self._grid.pixel_to_cell(u, v) for u, v in native + self._offset]
        return np.asarray(mapped) * self._unit, score
