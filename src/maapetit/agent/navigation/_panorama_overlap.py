"""歧义重叠的二次测量。行间统计只限制搜索，不提供求解约束。"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from statistics import median

from maapetit.agent.img_types import Frame
from .bundle_stitcher import extract_features, match_overlap

type Edge = tuple[int, int, float, float, float]
type Cell = tuple[int, int]
type Pair = tuple[int, int]


def _peers(cells: Sequence[Cell], rows: list[list[int]], measured: list[Edge]) -> list[list[float]]:
    # 边界短步只与同方向、同跨度、同列的短步比较。换行还须有相同的下一行布局。
    layout = [(cells[row[0]][1], cells[row[-1]][1], row[0] < row[-1]) for row in rows]
    groups = defaultdict(list)
    buckets: list[list[float]] = []
    for i, j, dx, _, _ in measured:
        r, col = cells[i]
        s, other = cells[j]
        bucket = groups[layout[r], layout[s], col, other, s - r]
        bucket.append(dx)
        buckets.append(bucket)
    return buckets


def remeasure_overlaps(
    tiles: Sequence[Frame], valid: Frame, cells: Sequence[Cell], rows: list[list[int]],
    measured: list[Edge], step: tuple[int, int], tolerance: float,
) -> dict[Pair, Edge]:
    """只对同类多行观测明显冲突的连接，寻找有独立纹理支持的另一个峰。"""
    sx, sy = step
    radius = round(3 * tolerance)
    replacements: dict[Pair, Edge] = {}
    for edge, peers in zip(measured, _peers(cells, rows, measured), strict=True):
        i, j, dx, _, _ = edge
        if len(peers) < 4:
            continue
        others = peers.copy()
        others.remove(dx)
        center = round(median(others))
        if abs(dx - center) <= radius:
            continue
        if sum(abs(x - center) <= radius / 2 for x in others) <= len(others) // 2:
            continue
        if cells[i][0] == cells[j][0]:
            bounds = max(6, center-radius), min(round(1.25*sx), valid.shape[1]-120, center+radius), -14, 14
        else:
            bounds = center-radius, center+radius, 6, min(round(1.25*sy), valid.shape[0]-88)
        x, y, score = match_overlap(
            extract_features(tiles[i]), extract_features(tiles[j]), bounds,
            prefer_consistent_patches=True, valid_mask=valid,
        )
        # 边界极值可能只是搜索区截断。跨行候选也须保留实际测得的纵移。
        if (score >= .63 and bounds[0] < x < bounds[1] and bounds[2] < y < bounds[3]
                and abs(x-dx) > 2*tolerance):
            replacements[i, j] = i, j, x, y, score * score
            if len(replacements) > len(measured) // 10:
                return {}
    return replacements


def supported_overlaps(
    cells: Sequence[Cell], measured: list[Edge], accepted: list[Edge], replacements: dict[Pair, Edge], tolerance: float,
) -> bool:
    """每条新测量须由相邻四图的另一条路径印证，不能靠自身权重或孤立的一组新峰通过。"""
    by_cell = {cell: i for i, cell in enumerate(cells)}
    original = {(i, j): dx for i, j, dx, _, _ in measured}
    shifts = {(i, j): dx for i, j, dx, _, _ in accepted}
    supported: set[Pair] = set()
    loops = []
    for a, (r, c) in enumerate(cells):
        b = by_cell.get((r, c+1))
        d = by_cell.get((r+1, c))
        e = by_cell.get((r+1, c+1))
        if b is None or d is None or e is None:
            continue
        square = {(a, b), (b, e), (a, d), (d, e)}
        if not square <= shifts.keys() or not square <= original.keys():
            continue
        error = shifts[a, b] + shifts[b, e] - shifts[a, d] - shifts[d, e]
        if abs(error) <= tolerance and (changed := square & replacements.keys()):
            loops.append(changed)
            before = original[a, b] + original[b, e] - original[a, d] - original[d, e]
            if len(changed) <= 2 and abs(before) > tolerance:
                supported.update(changed)
    # 连续重复地物的内部可能四条边都需要重测，必须能追溯到外围的原始观测。
    while True:
        size = len(supported)
        for loop in loops:
            if loop & supported:
                supported.update(loop)
        if len(supported) == size:
            return supported == replacements.keys()
