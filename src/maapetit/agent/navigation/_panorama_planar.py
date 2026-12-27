"""最大倍率拖扫。以实测重叠内容约束平移，行列编号仅给出方向和邻接关系。"""
from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from ._panorama_south import SouthEdge
from .bundle_stitcher import MIN_SCORE_CAP, extract_features, largest_valid_rect, match_overlap, solve_positions
from .map_rectify import build_rectify_valid_mask, rectify_map_tile
from .seam_compositor import composite_rows


class GridAlignmentError(ValueError):
    """证据不足时停止建图，避免发布断裂的地图。"""


type _Edge = tuple[int, int, float, float, float]
type _Cell = tuple[int, int]


def _horizontal(
    left: Frame, right: Frame, valid: Frame, sx: int, *, revisit: bool = False,
) -> tuple[float, float, float]:
    # 触及物理边缘时最后一步可能很短，折返还可能恰好回到原视图。
    limit = min(round(1.25 * sx), valid.shape[1] - 120)
    return match_overlap(
        left, right, (0 if revisit else 6, limit, -14, 14),
        prefer_consistent_patches=True, valid_mask=valid,
    )


def displaced_return(first: Frame, current: Frame, direction: int, *, rect: Frame, sx: int) -> bool:
    """仅保留在折返方向上确实走出原列的视图，忽略小幅拖动误差和静止动画。"""
    if first.shape != current.shape:
        return False
    left, right = (first, current) if direction > 0 else (current, first)
    valid = build_rectify_valid_mask(first.shape[1], first.shape[0], rect)
    dx, _, score = _horizontal(
        extract_features(rectify_map_tile(left, rect)), extract_features(rectify_map_tile(right, rect)),
        valid, sx, revisit=True,
    )
    return score >= MIN_SCORE_CAP and .2 * sx < dx < sx


def _offsets(row: list[int], anchor: int, widths: dict[int, float]) -> dict[int, float]:
    """以换行落点为原点，沿实测横向连接向两侧累计。遇到断点不猜测。"""
    start = row.index(anchor)
    x: dict[int, float] = {anchor: 0.}
    for i, j in pairwise(row[start:]):
        if i not in widths:
            break
        x[j] = x[i] + widths[i]
    for j, i in pairwise(reversed(row[:start+1])):
        if i not in widths:
            break
        x[i] = x[j] - widths[i]
    return x


def _cross_row(
    previous: dict[int, Frame], current: dict[int, Frame], cells: Sequence[_Cell],
    widths: dict[int, float], valid: Frame, step: tuple[int, int],
) -> list[_Edge]:
    sx, sy = step
    hy = min(round(1.25 * sy), valid.shape[0] - 88)
    side = min(round(.35 * sx), valid.shape[1] // 4)
    radius = round(.18 * sx)

    def search(i: int, j: int, center: int, span: int) -> tuple[float, float, float]:
        return match_overlap(
            previous[i], current[j], (center-span, center+span, 6, hy),
            prefer_consistent_patches=True, valid_mask=valid,
        )

    columns = {cells[j][1]: j for j in current}
    shared = [(i, columns[cells[i][1]]) for i in previous if cells[i][1] in columns]
    if not shared:
        return []
    matches = {(i, j): search(i, j, 0, side) for i, j in shared}
    # 拖动换行点的横移应接近零。两端若有独立匹配，也从该端累计，
    # 防止某个重复纹理造成的横向误差传遍整行。
    anchors = {(i, j): 0. for i, j in shared if j == i+1}
    for pair in (shared[0], shared[-1]):
        dx, _, score = matches[pair]
        if score >= MIN_SCORE_CAP:
            anchors[pair] = dx

    checked: dict[tuple[int, int], int] = {}
    for (left, right), shift in anchors.items():
        a = _offsets(list(previous), left, widths)
        b = _offsets(list(current), right, widths)
        for i, j in shared:
            if i not in a or j not in b:
                continue
            center = round(shift + b[j] - a[i])
            if not side < abs(center) <= sx or abs(center - checked.get((i, j), 0)) < radius:
                continue
            checked[i, j] = center
            candidate = search(i, j, center, radius)
            if abs(candidate[0] - center) < radius and candidate[2] > matches[i, j][2]:
                matches[i, j] = candidate
    # 同一列即使有多次观察，也只能贡献一次图像约束。位移预测本身不参与求解。
    return [(i, j, dx, dy, score * score) for (i, j), (dx, dy, score) in matches.items() if score >= MIN_SCORE_CAP]


def _measure(
    tiles: Sequence[Frame], valid: Frame, cells: Sequence[_Cell], rows: list[list[int]], step: tuple[int, int],
) -> list[_Edge]:
    # 先量同一行的实际横移，只保留相邻两行的特征。
    pairs: list[_Edge] = []
    widths: dict[int, float] = {}
    prev: dict[int, Frame] = {}
    for row in rows:
        curr = {i: extract_features(tiles[i]) for i in row}
        for i, j in pairwise(row):
            dx, dy, score = _horizontal(curr[i], curr[j], valid, step[0])
            if score >= MIN_SCORE_CAP:
                widths[i] = dx
                pairs.append((i, j, dx, dy, score * score))
        if prev:
            pairs.extend(_cross_row(prev, curr, cells, widths, valid, step))
        prev = curr
    return pairs


def _verified_rows(
    cells: Sequence[_Cell], edges: Sequence[_Edge], rows: list[list[int]],
) -> list[int]:
    neighbours: list[list[int]] = [[] for _ in cells]
    supports: list[set[int]] = [set() for _ in rows[1:]]
    for i, j, *_ in edges:
        neighbours[i].append(j)
        neighbours[j].append(i)
        row, col = cells[i]
        if cells[j][0] != row:
            supports[row].add(col)
    for r, columns in enumerate(supports):
        shared = {cells[i][1] for i in rows[r]} & {cells[i][1] for i in rows[r + 1]}
        # 东西两侧都要有图像证据，不能把数千像素宽的一整行挂在单侧。
        if (len(columns) < max(2, (len(shared) + 1) // 2)
                or 2 * (max(columns) - min(columns)) < max(shared) - min(shared)):
            raise GridAlignmentError(f"第 {r+1}、{r+2} 行跨列重叠不足（可靠列 {len(columns)}/{len(shared)}）")
    seen, stack = {0}, [0]
    while stack:
        for j in neighbours[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    if len(seen) != len(cells):
        raise GridAlignmentError(f"仅 {len(seen)}/{len(cells)} 张图块通过连通性检查")
    return [len(cols) for cols in supports]


def _solve_grid(
    cells: Sequence[_Cell], rows: list[list[int]], measured: list[_Edge], step: tuple[int, int],
) -> tuple[list[tuple[int, int]], list[_Edge], dict[str, Any]]:
    sx, sy = step
    # 横拖不应改变行高。换行距离由重叠列投票，避免山体高度造成的局部视差累积成旋转。
    shifts: list[list[float]] = [[] for _ in rows[1:]]
    for i, j, _, dy, _ in measured:
        if cells[i][0] != cells[j][0]:
            shifts[cells[i][0]].append(dy)
    heights = [float(np.median(s)) if s else 0. for s in shifts]
    tolerance = max(6., .085 * sy)
    edges: list[_Edge] = []
    for i, j, dx, dy, weight in measured:
        r = cells[i][0]
        height = heights[r] if r != cells[j][0] else 0.
        if abs(dy - height) <= tolerance:
            edges.append((i, j, dx, height, weight))
    _verified_rows(cells, edges, rows)
    positions, residuals = solve_positions(len(cells), edges)
    # 一处重复纹理造成的整步误配也会拉偏两侧的真实连接。先剔除极端
    # 偏差后再复算一次，最终的跨度、连通性与残差要求均保持不变。
    if np.max(residuals) > 2 * tolerance and np.count_nonzero(residuals > tolerance) > 1:
        del edges[int(np.argmax(residuals))]
        _verified_rows(cells, edges, rows)
        positions, residuals = solve_positions(len(cells), edges)
    keep = [e for e, error in zip(edges, residuals) if error <= tolerance]
    counts = _verified_rows(cells, keep, rows)
    if len(keep) != len(edges):
        positions, residuals = solve_positions(len(cells), keep)
    if not np.isfinite(positions).all() or np.max(residuals) > tolerance:
        raise GridAlignmentError("重叠图块的位移相互矛盾")
    for r, ids in enumerate(rows):
        horizontal = np.diff(positions[ids, 0])
        if np.any((horizontal < 4) | (horizontal > 1.3 * sx)) or np.ptp(positions[ids, 1]) > 2:
            raise GridAlignmentError(f"第 {r+1} 行图块方向或间距异常")
    for i, ((r, c), (nr, nc)) in enumerate(zip(cells, cells[1:])):
        if nr == r + 1 and nc == c and abs(positions[i+1, 0] - positions[i, 0]) > sx * .2:
            raise GridAlignmentError(f"第 {r+1}、{nr+1} 行换行时横向漂移过大")
    origins = np.rint(positions - positions.min(axis=0)).astype(int)
    quality = {
        "row_support": counts, "measured_edges": len(measured),
        "residual_max_px": round(float(np.max(residuals)), 2),
        "residual_median_px": round(float(np.median(residuals)), 2),
    }
    return [(int(x), int(y)) for x, y in origins], keep, quality


def stitch_zoom_grid(
    raw: Sequence[Frame], cells: Sequence[_Cell], rect: Frame, *,
    step: tuple[int, int], scale: float, canvas_limit: tuple[int, int], south: SouthEdge | None = None,
) -> tuple[Frame, dict[str, Any]]:
    """在原始分辨率测位、选缝并裁边，一次性更新图块原点和输出比例。"""
    if not raw or len(raw) != len(cells) or len(set(cells)) != len(raw):
        raise GridAlignmentError("图块与扫描行列不一致")
    # 扩扫可能最后回到起始行以北，网格索引允许负数，原始帧序号保持不变。
    first = min(r for r, _ in cells)
    cells = [(r - first, c) for r, c in cells]
    levels = sorted({r for r, _ in cells})
    if len(levels) < 2 or levels != list(range(len(levels))):
        raise GridAlignmentError("扫描行不连续")
    rows = [sorted((i for i, cell in enumerate(cells) if cell[0] == r), key=cells.__getitem__) for r in levels]
    h, w = raw[0].shape[:2]
    if any(tile.shape != raw[0].shape for tile in raw):
        raise GridAlignmentError("扫描视口尺寸变化")
    valid = build_rectify_valid_mask(w, h, rect)
    tiles = [rectify_map_tile(tile, rect) for tile in raw]
    measured = _measure(tiles, valid, cells, rows, step)
    origins, edges, quality = _solve_grid(cells, rows, measured, step)
    if max(x for x, _ in origins) + w > canvas_limit[0] or max(y for _, y in origins) + h > canvas_limit[1]:
        raise GridAlignmentError("拼接范围超出画布上限")
    canvas, mask = composite_rows(
        tiles, origins, rows, [(e[0], e[1]) for e in edges], tile_valid_mask=valid,
        protect_highlights=True, skip_blank_pixels=True, align_rows=True,
    )
    x1, y1, x2, y2 = largest_valid_rect(mask)
    retained = (x2 - x1) * (y2 - y1) / mask.size
    if retained < .85:
        raise GridAlignmentError(f"无缺口矩形仅覆盖画布的 {retained:.1%}，请检查边缘或缺失区域")
    image = np.ascontiguousarray(canvas[y1:y2, x1:x2])
    if np.mean(image.max(axis=2) <= 6) > .002:
        raise GridAlignmentError("拼接内部存在未覆盖的黑色区域")
    if south is not None:
        image, inset, filled = south.extend(image, origins, rect, (x1, y1, x2, y2))
        added = image.shape[0] - (y2 - y1)
        if added:
            if y2 + added > canvas_limit[1]:
                raise GridAlignmentError("南侧补扫超出画布上限")
            x1 += inset
            x2, y2 = x1 + image.shape[1], y1 + image.shape[0]
            quality.update(south_extension_px=added, interpolated_sea_px=filled)
    if scale != 1.:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    canvas_h = max(mask.shape[0], y2)
    retained = (x2 - x1) * (y2 - y1) / (mask.shape[1] * canvas_h)
    quality.update(crop_xyxy=[x1, y1, x2, y2], canvas_size=[mask.shape[1], canvas_h], retained=round(retained, 5))
    transforms = {
        str(i): [[1., 0., (x - x1) * scale], [0., 1., (y - y1) * scale]] for i, (x, y) in enumerate(origins)
    }
    return image, {
        "stitch_mode": "planar_grid", "stitch_quality": quality, "valid_edge_count": len(edges),
        "origin_px": [(origins[0][0] - x1) * scale, (origins[0][1] - y1) * scale],
        "tile_transforms": transforms, "already_cropped_valid": True, "H_rect": rect.tolist(),
    }
