"""歧义重叠的二次测量。行间统计只限制搜索，不提供求解约束。"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import math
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


def _closure(edges: dict[Pair, Edge], a: int, b: int, d: int, e: int) -> float:
    return math.hypot(*(edges[a, b][i] + edges[b, e][i] - edges[a, d][i] - edges[d, e][i]
                        for i in (2, 3)))


def _supported(
    cells: Sequence[Cell], measured: list[Edge], accepted: list[Edge], replacements: dict[Pair, Edge], tolerance: float,
) -> set[Pair]:
    """Require the measured loop to close in both dimensions, before row-height normalisation."""
    by_cell = {cell: i for i, cell in enumerate(cells)}
    original = {e[:2]: e for e in measured}
    shifts = {e[:2]: replacements.get(e[:2], original.get(e[:2], e)) for e in accepted}
    supported: set[Pair] = set()
    loops = []
    for a, (r, c) in enumerate(cells):
        b = by_cell.get((r, c+1))
        d = by_cell.get((r+1, c))
        e = by_cell.get((r+1, c+1))
        if b is None or d is None or e is None:
            continue
        square = {(a, b), (b, e), (a, d), (d, e)}
        changed = square & replacements.keys()
        if not changed or not square <= shifts.keys() or not square <= original.keys():
            continue

        if _closure(shifts, a, b, d, e) <= tolerance:
            loops.append(changed)
            if len(changed) == 1 and _closure(original, a, b, d, e) > tolerance:
                supported.update(changed)
    while True:
        size = len(supported)
        for loop in loops:
            # A square solves one missing vector. Multiple free edges
            # can agree on the same wrong displacement and cancel.
            if len(loop - supported) == 1 and loop & supported:
                supported.update(loop)
        if len(supported) == size:
            return supported


def supported_overlaps(
    cells: Sequence[Cell], measured: list[Edge], accepted: list[Edge], replacements: dict[Pair, Edge], tolerance: float,
) -> bool:
    return _supported(cells, measured, accepted, replacements, tolerance) == replacements.keys()


def _diagonal(
    a: Frame, b: Frame, valid: Frame, expected: tuple[float, float], tolerance: float,
) -> tuple[float, float] | None:
    # Never count the reverse direction as an independent vote. It tests
    # peak stability when template and search region swap roles.
    left, right = extract_features(a), extract_features(b)
    span = round(3*tolerance)
    offsets = []
    for first, second, sign in ((left, right, 1), (right, left, -1)):
        cx, cy = (round(x*sign) for x in expected)
        bounds = cx-span, cx+span, cy-span, cy+span
        x, y, score = match_overlap(first, second, bounds, valid_mask=valid, prefer_consistent_patches=True)
        offset = x*sign, y*sign
        if not (score >= .63 and bounds[0] < x < bounds[1] and bounds[2] < y < bounds[3]
                and math.dist(offset, expected) <= tolerance):
            return None
        offsets.append(offset)
    if math.dist(*offsets) > tolerance / 2:
        return None
    return offsets[0]


def cross_row_witnesses(
    tiles: Sequence[Frame], valid: Frame, cells: Sequence[Cell], measured: list[Edge],
    accepted: list[Edge], replacements: dict[Pair, Edge], tolerance: float,
) -> list[dict[str, object]]:
    """For broken squares, independently measure both diagonals above AND below the proposed edge."""
    missing = replacements.keys() - _supported(cells, measured, accepted, replacements, tolerance)
    retained = {e[:2] for e in accepted}
    if len(missing) > 4 or not missing <= retained:
        return []
    original = {e[:2]: e for e in measured}
    anchors = (retained & original.keys()) - replacements.keys()
    by_cell = {cell: i for i, cell in enumerate(cells)}
    receipts: list[dict[str, object]] = []
    for i, j in sorted(missing):
        if (cells[i][0] != cells[j][0] or (i, j) not in original
                or abs(replacements[i, j][2] - original[i, j][2]) <= 2*tolerance):
            return []
        _, _, dx, dy, _ = replacements[i, j]
        for side in (-1, 1):
            for a, b, sign in ((i, j, 1), (j, i, -1)):
                r, c = cells[b]
                witness = by_cell.get((r+side, c))
                if witness is None:
                    return []
                vertical = (b, witness) if side > 0 else (witness, b)
                if vertical not in anchors:
                    return []
                _, _, x, y, _ = original[vertical]
                expected = sign*dx + side*x, sign*dy + side*y
                match = _diagonal(tiles[a], tiles[witness], valid, expected, tolerance)
                if match is None:
                    return []
                receipts.append({"pair": [i, j], "triangle": [a, b, witness],
                                 "offset_px": [round(v, 3) for v in match],
                                 "error_px": round(math.dist(match, expected), 3)})
    return receipts
