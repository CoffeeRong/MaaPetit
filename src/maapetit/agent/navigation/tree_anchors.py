"""只在已对齐的世界栅格上，从两个 NVDB 通行面推断紧凑的树干候选。"""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import F32Array, MaskBool, U8Array
from .game_cache import GameCacheWorld, NavPolygon, WorldGrid

_SUB = 4
_SAMPLES = 3  # 每个子格内再做 3×3 采样，避免用单条三角形边界推断碰撞。
_CROSS = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
_EXCLUDED = ("Fishing", "SeaCatchingArea", "Cliff", "Farmland", "Water", "Dock", "Flower", "Shoal", "Waterfall")


def _holes(grid: WorldGrid, polygons: tuple[NavPolygon, ...]) -> U8Array:
    scale = _SUB * _SAMPLES
    pixels = np.ones((grid.height * scale, grid.width * scale), np.uint8)
    for poly in polygons:
        verts = np.asarray(poly.vertices)
        xy = np.column_stack(grid.world_position(verts[:, 0], verts[:, 2]))
        if not np.isfinite(xy).all() or np.max(np.abs(xy)) > 1e5:
            continue
        # 栅格整数坐标指单元格中心，底图像素从单元格左上角起算。
        contour = np.rint((xy + .5) * scale - .5).astype(np.int32)
        cv2.fillPoly(pixels, [contour], (0,))
    return pixels.reshape(grid.height * _SUB, _SAMPLES, grid.width * _SUB, _SAMPLES).sum((1, 3), dtype=np.uint8)


def _dry_support(
    core: MaskBool, x: int, y: int, blocked: MaskBool, heights: F32Array, delta: F32Array, has_rim: bool,
) -> bool:
    rows, cols = np.nonzero(core)
    cells = np.zeros((3 + (y % _SUB + core.shape[0] - 1) // _SUB,
                      3 + (x % _SUB + core.shape[1] - 1) // _SUB), np.uint8)
    left, top = x // _SUB - 1, y // _SUB - 1
    if left < 0 or top < 0:
        return False
    cells[(rows + y) // _SUB - top, (cols + x) // _SUB - left] = 1
    around = cv2.dilate(cells, _CROSS)
    dy, dx = np.nonzero(around)
    yy, xx = dy + top, dx + left
    if yy.max() >= heights.shape[0] or xx.max() >= heights.shape[1] or blocked[yy, xx].any():
        return False
    dry = heights[yy, xx][cells[dy, dx] == 0]
    dry = dry[np.isfinite(dry)]
    gain = np.maximum(0, delta[yy, xx]).sum()
    return bool(dry.size >= 3 and np.ptp(dry) <= .20 and gain > .02 and (has_rim or gain >= .08))


def _centers(
    hard: MaskBool, rim: MaskBool, blocked: MaskBool, heights: F32Array, delta: F32Array,
) -> list[tuple[float, float]]:
    # 先连通再排除区域。提前切掉水岸或禁区会把大建筑边缘拆成很多小树。
    _, labels, stats, centers = cv2.connectedComponentsWithStats(hard.astype(np.uint8), connectivity=4)
    result = []
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if not (2 <= area <= 6 * _SUB**2 and max(w, h) <= 3 * _SUB and 3 * area >= w * h):
            continue
        if min(w, h) * 3 < max(w, h) or min(x, y) <= 0 or x + w >= hard.shape[1] or y + h >= hard.shape[0]:
            continue
        core = labels[y:y+h, x:x+w] == i
        edge = cv2.dilate(np.pad(core.astype(np.uint8), 1), _CROSS)
        has_rim = bool(np.any((edge > 0) & rim[y-1:y+h+1, x-1:x+w+1]))
        if _dry_support(core, x, y, blocked, heights, delta, has_rim):
            cx, cy = (centers[i] + .5) / _SUB
            result.append((float(cx), float(cy)))
    return result


def trunk_candidates(world: GameCacheWorld) -> list[tuple[float, float]]:
    """返回底图格坐标。没有第二通行面时，单独的碰撞孔不足以证明有树。"""
    grid = world.grid
    if not world.polygons or not world.clearance_polygons or max(grid.width, grid.height) > 512:
        return []
    primary = _holes(grid, world.polygons)
    other = _holes(grid, world.clearance_polygons)
    hard = primary >= 3
    rim = (other >= 5) & ~hard
    delta = (other.astype(np.float32) - primary).reshape(grid.height, _SUB, grid.width, _SUB).mean((1, 3))
    blocked = np.zeros_like(world.nav.height, dtype=bool)
    for name in _EXCLUDED:
        if name in world.layers:
            blocked |= world.layers[name].mask
    return _centers(hard, rim, blocked, world.nav.height, delta / _SAMPLES**2)
