"""最大倍率拖扫。以实测重叠内容约束平移，行列编号仅给出方向和邻接关系。"""
from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from ._panorama_overlap import (
    Cell as _Cell, Edge as _Edge, cross_row_witnesses, recover_overlaps, remeasure_overlaps,
    spans_row as _spans_row, supported_overlaps,
)
from ._panorama_south import SouthEdge
from ._panorama_water import SeaModel
from .bundle_stitcher import MIN_SCORE_CAP, extract_features, largest_valid_rect, match_overlap, solve_positions
from .map_rectify import build_rectify_valid_mask, rectify_map_tile
from .stitch import StitchConflict, visibility


class GridAlignmentError(StitchConflict):
    """证据不足时停止建图，避免发布断裂的地图。"""


class _MissingSupport(GridAlignmentError):
    """A gap in measured coverage or a failed endpoint validation."""


class _OverlapConflict(GridAlignmentError):
    """仅已连通但测量相互矛盾的网格可以尝试重测。"""


_MAX_SOLVES = 5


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


def _recheck_noisy_columns(
    matches: dict[tuple[int, int], tuple[float, float, float]],
    previous: dict[int, Frame], current: dict[int, Frame], valid: Frame, side: int, height: int,
) -> None:
    """细雨等孤立亮点会压低补丁得分。已有可靠换行证据时，复核接近门槛的同列测量。"""
    strong = [dy for _, dy, score in matches.values() if score >= MIN_SCORE_CAP]
    if len(strong) < max(2, (len(matches)+1)//2):
        return
    shift = float(np.median(strong))
    for (i, j), (dx, dy, score) in matches.items():
        if not .8 * MIN_SCORE_CAP <= score < MIN_SCORE_CAP or abs(dy - shift) > 8:
            continue
        # Search the original full range, not a window centred on the weak
        # guess. Repeated terrain can produce a stronger but different peak.
        x, y, support = match_overlap(
            cv2.medianBlur(previous[i], 3), cv2.medianBlur(current[j], 3), (-side, side, 6, height),
            prefer_consistent_patches=True, valid_mask=valid,
        )
        if support >= MIN_SCORE_CAP and (x-dx)**2 + (y-dy)**2 <= 1.5**2:
            matches[i, j] = x, y, support


def _row_tolerance(sy: int) -> float:
    return max(6., .085 * sy)


def _recover_turn(
    matches: dict[tuple[int, int], tuple[float, float, float]], cells: Sequence[_Cell],
    previous: dict[int, Frame], current: dict[int, Frame], valid: Frame, step: tuple[int, int], hy: int,
) -> list[int]:
    """Only revisit a broken consensus while both rows' features are still resident."""
    scores = {p: dy for p, (_, dy, score) in matches.items() if score >= MIN_SCORE_CAP}
    if len(scores) < 2:
        return []
    sx, sy = step
    tolerance = _row_tolerance(sy)
    shared = {cells[i][1] for i, _ in matches}
    center = float(np.median(list(scores.values())))
    support = {cells[i][1] for (i, _), dy in scores.items() if abs(dy-center) <= tolerance}
    if _spans_row(support, shared):
        return []
    anchors = {p: dy for p, dy in scores.items() if matches[p][2] >= .8}
    columns = {cells[i][1] for i, _ in anchors}
    if (len(columns) < 2 or 2 * (max(columns)-min(columns)) < max(shared)-min(shared)
            or max(anchors.values()) - min(anchors.values()) > tolerance):
        return []
    # An endpoint pair proposes a search band, never an extra edge. Disagreement
    # between strong votes, or a non-unique peak in either direction, abstains.
    cy = round(float(np.median(list(anchors.values()))))
    cx = round(float(np.median([matches[p][0] for p in anchors])))
    mx, my = min(round(.15*sx), round(2*tolerance)), round(1.5*tolerance)
    lo, hi = max(6, cy-my), min(hy, cy+my)
    if hi-lo < 3 or mx < 2 or any(abs(matches[p][0] - cx) >= mx for p in anchors):
        return []
    revised = {p: matches[p] for p in anchors}
    for i, j in matches:
        if (i, j) in anchors:
            continue
        dx, dy, score = match_overlap(
            previous[i], current[j], (cx-mx, cx+mx, lo, hi), 1, True, valid, min_vertical_gap=.06,
        )
        if score < .65 or abs(dy-cy) > tolerance:
            continue
        rx, ry, other = match_overlap(
            current[j], previous[i], (-cx-mx, -cx+mx, -hi, -lo), 1, True, valid, min_vertical_gap=.06,
        )
        if other >= .65 and (dx+rx)**2 + (dy+ry)**2 <= 1.5**2:
            revised[i, j] = dx, dy, min(score, other)
    if len(revised) == len(anchors) or not _spans_row({cells[i][1] for i, _ in revised}, shared):
        return []
    matches.clear()
    matches.update(revised)
    return sorted(cells[i][1] for i, j in revised if (i, j) not in anchors)


def _cross_row(
    previous: dict[int, Frame], current: dict[int, Frame], cells: Sequence[_Cell],
    widths: dict[int, float], valid: Frame, step: tuple[int, int],
    rechecks: dict[int, list[int]] | None = None,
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
    _recheck_noisy_columns(matches, previous, current, valid, side, hy)
    recovered = _recover_turn(matches, cells, previous, current, valid, step, hy)
    if recovered and rechecks is not None:
        rechecks[cells[shared[0][0]][0]] = recovered
    # 同一列即使有多次观察，也只能贡献一次图像约束。位移预测本身不参与求解。
    return [(i, j, dx, dy, score * score) for (i, j), (dx, dy, score) in matches.items() if score >= MIN_SCORE_CAP]


def _measure(
    tiles: Sequence[Frame], valid: Frame, cells: Sequence[_Cell], rows: list[list[int]], step: tuple[int, int],
    rechecks: dict[int, list[int]] | None = None,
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
            pairs.extend(_cross_row(prev, curr, cells, widths, valid, step, rechecks))
        prev = curr
    return pairs


def _verified_rows(
    cells: Sequence[_Cell], edges: Sequence[_Edge], rows: list[list[int]],
    lateral: set[tuple[int, int]] | None = None,
) -> list[int]:
    neighbours: list[list[int]] = [[] for _ in cells]
    supports: list[set[int]] = [set() for _ in rows[1:]]
    for i, j, *_ in edges:
        # 斜向复核仅参与位移估计，不能补足缺失的同列覆盖或连通性。
        if cells[i][0] != cells[j][0] and cells[i][1] != cells[j][1]:
            continue
        neighbours[i].append(j)
        neighbours[j].append(i)
        row, col = cells[i]
        if cells[j][0] != row and (not lateral or (i, j) not in lateral):
            supports[row].add(col)
    for r, columns in enumerate(supports):
        shared = {cells[i][1] for i in rows[r]} & {cells[i][1] for i in rows[r + 1]}
        # 东西两侧都要有图像证据，不能把数千像素宽的一整行挂在单侧。
        if not _spans_row(columns, shared):
            raise _MissingSupport(f"第 {r+1}、{r+2} 行跨列重叠不足（可靠列 {len(columns)}/{len(shared)}）", at=(r+1, None))
    seen, stack = {0}, [0]
    while stack:
        for j in neighbours[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    if len(seen) != len(cells):
        lost = next(i for i in range(len(cells)) if i not in seen)
        r, c = cells[lost]
        raise _MissingSupport(f"仅 {len(seen)}/{len(cells)} 张图块通过连通性检查，第 {r+1} 行第 {c+1} 列断开", at=(r+1, c+1))
    return [len(cols) for cols in supports]


def _check_positions(
    cells: Sequence[_Cell], rows: list[list[int]], positions: Frame, sx: int,
) -> None:
    for r, ids in enumerate(rows):
        horizontal = np.diff(positions[ids, 0])
        if np.any((horizontal < 4) | (horizontal > 1.3 * sx)) or np.ptp(positions[ids, 1]) > 2:
            bad = np.flatnonzero((horizontal < 4) | (horizontal > 1.3*sx))
            column = int(bad[0])+2 if bad.size else int(np.argmax(np.abs(positions[ids, 1]-positions[ids[0], 1])))+1
            raise _OverlapConflict(f"第 {r+1} 行图块方向或间距异常", at=(r+1, column))
    for i, ((r, c), (nr, nc)) in enumerate(zip(cells, cells[1:])):
        if nr == r + 1 and nc == c and abs(positions[i+1, 0] - positions[i, 0]) > sx * .2:
            raise _OverlapConflict(f"第 {r+1}、{nr+1} 行换行时横向漂移过大", at=(r+1, None))


def _cross_check(
    suspect: _Edge, edges: list[_Edge], tiles: Sequence[Frame], valid: Frame, sx: int, tolerance: float,
) -> list[_Edge]:
    """用紧邻的上下两行分别闭合三角形。预测只用于找重叠区，不作为图像测量值。"""
    i, j, dx, dy, _ = suspect
    if dy:
        return []
    # 交错扫描时，上一行离 i 最近的图块可能与 j 同列。只查横移小于半步的斜向重叠。
    candidates: dict[bool, tuple[int, int, float, float]] = {}
    for a, b, shift, height, _ in edges:
        if not height:
            continue
        if a in (i, j):
            left, right = (j if a == i else i), b
            expected = shift + (-dx if a == i else dx)
        elif b in (i, j):
            left, right = a, (j if b == i else i)
            expected = shift + (dx if b == i else -dx)
        else:
            continue
        if abs(expected) < .5 * sx:
            below = a in (i, j)
            if below in candidates:
                return []  # 两个短步都可能闭合，不靠遍历顺序选边。
            candidates[below] = (left, right, expected, height)
    if len(candidates) != 2:
        return []
    links: list[_Edge] = []
    span = round(3 * tolerance)
    for a, b, expected, height in candidates.values():
        center = round(expected)
        mx, my, score = match_overlap(
            extract_features(tiles[a]), extract_features(tiles[b]),
            (center-span, center+span, 6, round(height + 2*tolerance)),
            prefer_consistent_patches=True, valid_mask=valid,
        )
        if not (score >= .63 and abs(mx-expected) <= tolerance and abs(my-height) <= tolerance):
            return []
        # 上下两次观测共用同一对视口，合计权重不超过一条独立连接。
        links.append((a, b, mx, height, .5 * score * score))
    return links


def _fit_grid(
    tiles: Sequence[Frame], valid: Frame,
    cells: Sequence[_Cell], rows: list[list[int]], measured: list[_Edge], sx: int, tolerance: float,
    *, separate_axes: bool = False, witnesses: Sequence[_Edge] = (),
) -> tuple[list[tuple[int, int]], list[_Edge], dict[str, Any]]:
    # 横拖不应改变行高。换行距离由重叠列投票，避免山体高度造成的局部视差累积成旋转。
    shifts: list[list[float]] = [[] for _ in rows[1:]]
    for i, j, dx, dy, weight in measured:
        if not (np.isfinite((dx, dy, weight)).all() and weight > 0):
            raise GridAlignmentError(f"图块 {i}→{j} 的位移或置信度无效", at=(cells[i][0]+1, cells[i][1]+1))
        if cells[i][0] != cells[j][0]:
            shifts[cells[i][0]].append(dy)
    heights = [float(np.median(s)) if s else 0. for s in shifts]
    edges: list[_Edge] = []
    lateral: set[tuple[int, int]] = set()
    # Keep high-confidence shore evidence even when its vertical component
    # lost the vote or a new measurement displaced the original constraint.
    endpoints = set()
    for i, j, dx, _, weight in (*witnesses, *measured):
        r = cells[i][0]
        if (cells[j][0] == r+1 and weight >= .90**2 and abs(dx) <= max(5., .5*tolerance)
                and i in (rows[r][0], rows[r][-1]) and j in (rows[r+1][0], rows[r+1][-1])):
            endpoints.add((i, j, dx))
    for i, j, dx, dy, weight in measured:
        r = cells[i][0]
        height = heights[r] if r != cells[j][0] else 0.
        if abs(dy - height) <= tolerance:
            edges.append((i, j, dx, height, weight))
        elif separate_axes and height and weight >= .90**2 and abs(dy-height) <= 2*tolerance:
            # Horizontal alignment at a cliff lip is still measured. Only
            # the other columns can establish this row's vertical position.
            lateral.add((i, j))
            edges.append((i, j, dx, height, weight))
    # 对明显的整步误配先单独复算，避免一次拖偏多条好边。连续高地造成的同向偏差
    # 按同一轮实测残差剔除。重算后若只剩一条有争议的横边，先让相邻行独立核验。
    rounds: list[dict[str, Any]] = []
    checks: list[_Edge] = []
    rejected = 0
    budget = max(1, len(edges) // 10)
    context = ""
    for attempt in range(1, _MAX_SOLVES + 1):
        try:
            counts = _verified_rows(cells, edges, rows, lateral)
            positions, residuals = solve_positions(len(cells), edges)
            if not np.isfinite(positions).all() or not np.isfinite(residuals).all():
                raise GridAlignmentError("图块位移或残差无效")
            _check_positions(cells, rows, positions, sx)
        except GridAlignmentError as exc:
            if context:
                raise _OverlapConflict(f"{context}第 {attempt} 轮{exc}", at=exc.at) from exc
            raise
        worst = int(np.argmax(residuals))
        peak = float(residuals[worst])
        i, j = edges[worst][:2]
        record: dict[str, Any] = {"links": len(edges), "max_px": round(peak, 3), "max_pair": [i, j]}
        rounds.append(record)
        if peak <= tolerance:
            break
        context = (f"第 {attempt} 轮图块 {i}→{j} 残差 {peak:.2f} 像素"
                   f"（上限 {tolerance:.3f}），")
        bad = np.flatnonzero(residuals > tolerance)
        if attempt == _MAX_SOLVES:
            raise _OverlapConflict(context + "重算后位移仍有冲突", at=(cells[i][0]+1, cells[i][1]+1))
        if peak > 2 * tolerance or (separate_axes and len(bad) > 1):
            bad = np.array([worst])
        elif len(bad) == 1 and not checks:
            checks = _cross_check(edges[worst], edges, tiles, valid, sx, tolerance)
            if checks:
                record["cross_checks"] = [list(e[:2]) for e in checks]
                edges.extend(checks)
                continue
        rejected += len(bad)
        if rejected > budget:
            raise _OverlapConflict(context + f"异常连接超过 {budget} 条", at=(cells[i][0]+1, cells[i][1]+1))
        record["rejected"] = [[*edges[k][:2], round(float(residuals[k]), 3)] for k in bad]
        for k in reversed(bad):
            del edges[k]
    origins = np.rint(positions - positions.min(axis=0)).astype(int)
    side_error, a, b = max(((abs(origins[j, 0]-origins[i, 0]-x), i, j) for i, j, x in endpoints),
                           default=(0., 0, 0))
    if side_error > tolerance:
        raise _MissingSupport(f"图块 {a}→{b} 边端横移偏差 {side_error:.1f} 像素", at=(cells[a][0]+1, None))
    quality = {
        "endpoint_checks": len(endpoints), "endpoint_max_px": round(float(side_error), 3),
        "horizontal_only": [list(p) for p in sorted(lateral)],
        "row_support": counts, "measured_edges": len(measured) + len(checks),
        "fit_rounds": rounds, "residual_limit_px": round(tolerance, 3),
        "residual_max_px": round(float(np.max(residuals)), 2),
        "residual_median_px": round(float(np.median(residuals)), 2),
    }
    return [(int(x), int(y)) for x, y in origins], edges, quality


def _solve_grid(
    tiles: Sequence[Frame], valid: Frame,
    cells: Sequence[_Cell], rows: list[list[int]], measured: list[_Edge], step: tuple[int, int],
) -> tuple[list[tuple[int, int]], list[_Edge], dict[str, Any]]:
    tolerance = _row_tolerance(step[1])
    try:
        return _fit_grid(tiles, valid, cells, rows, measured, step[0], tolerance)
    except _MissingSupport as original:
        revised, detail = recover_overlaps(tiles, valid, cells, rows, measured, step, tolerance)
        try:
            positions, edges, quality = _fit_grid(
                tiles, valid, cells, rows, revised, step[0], tolerance, separate_axes=True, witnesses=measured,
            )
        except GridAlignmentError as exc:
            reasons = _declined(detail)
            raise GridAlignmentError(f"{original}。双向复核后仍未通过，{exc}{reasons}", at=exc.at or original.at) from exc
        # One lucky match is not enough to attach a previously isolated tile.
        seen = {i for edge in measured for i in edge[:2]}
        for i in set(range(len(cells))) - seen:
            neighbors = {v if u == i else u for u, v, *_ in edges if i in (u, v)}
            if len(neighbors) < 2:
                r, c = cells[i]
                raise GridAlignmentError(
                    f"第 {r+1} 行第 {c+1} 列图块 {i} 缺少独立的第二处重叠{_declined(detail)}", at=(r+1, c+1),
                ) from original
        quality.update(recovery=detail, initial_conflict=str(original))
        return positions, edges, quality
    except _OverlapConflict as original:
        # 只重测一次。保留原始图块、所有连接和相同的连通性、质量与画布限制。
        replacements = remeasure_overlaps(tiles, valid, cells, rows, measured, step, tolerance)
        if not replacements:
            raise
        revised = [replacements.get(e[:2], e) for e in measured]
        try:
            positions, edges, quality = _fit_grid(
                tiles, valid, cells, rows, revised, step[0], tolerance, witnesses=measured,
            )
        except GridAlignmentError as exc:
            raise GridAlignmentError(f"{original}。重测后仍未通过，{exc}", at=exc.at or original.at) from exc
        if not supported_overlaps(cells, measured, edges, replacements, tolerance):
            witnesses = cross_row_witnesses(tiles, valid, cells, measured, edges, replacements, tolerance)
            if not witnesses:
                raise GridAlignmentError(f"{original}。重测连接缺少邻图闭合证据", at=original.at) from original
            quality["diagonal_checks"] = witnesses
        quality["overlap_rechecks"] = [
            {"pair": [i, j], "from_dx": round(dx, 3), "to_dx": round(x, 3),
             "from_score": round(weight**.5, 4), "to_score": round(new_weight**.5, 4)}
            for (i, j, dx, _, weight), (_, _, x, _, new_weight) in zip(measured, revised, strict=True)
            if (i, j) in replacements
        ]
        quality["initial_conflict"] = str(original)
        return positions, edges, quality


def _declined(detail: dict[str, object]) -> str:
    causes = detail.get("rejections")
    if not isinstance(causes, dict) or not causes:
        return ""
    return "（" + "，".join(f"{reason} {n}" for reason, n in causes.items()) + "）"


def format_grid_fit(quality: dict[str, Any]) -> list[str]:
    """图块编号与调试目录中的 tile_XX.png 一致，从 0 开始。"""
    lines = []
    if repaired := quality.get("recovery"):
        lines.append(f"{quality['initial_conflict']}。双向复核 {len(repaired['bidirectional'])} 条，"
                     f"跨一格 {len(repaired.get('skipped_neighbor', []))} 条，"
                     f"排除 {len(repaired['withheld'])} 条争议连接{_declined(repaired)}，"
                     f"边端横移最大偏差 {quality['endpoint_max_px']} 像素。")
    if checks := quality.get("overlap_rechecks"):
        lines.append(f"首次拼接冲突，{quality['initial_conflict']}。已按原图重测 {len(checks)} 条连接并通过邻图闭合检查。")
    for number, fit in enumerate(quality.get("fit_rounds", ()), 1):
        i, j = fit["max_pair"]
        detail = ""
        if removed := fit.get("rejected"):
            detail = "，排除 " + "、".join(f"{a}→{b}（{error:.2f}）" for a, b, error in removed)
        elif checks := fit.get("cross_checks"):
            detail = "，补充邻行复核 " + "、".join(f"{a}→{b}" for a, b in checks)
        lines.append(f"拼接第 {number} 轮 {fit['links']} 条连接，图块 {i}→{j} 最大残差 {fit['max_px']:.3f} 像素"
                     f"（上限 {quality['residual_limit_px']:.3f}）{detail}。")
    return lines


def stitch_zoom_grid(
    raw: Sequence[Frame], cells: Sequence[_Cell], rect: Frame, *,
    step: tuple[int, int], scale: float, canvas_limit: tuple[int, int], south: SouthEdge | None = None,
    model: SeaModel | None = None, private_mask: Frame | None = None,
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
    rechecks: dict[int, list[int]] = {}
    measured = _measure(tiles, valid, cells, rows, step, rechecks)
    origins, edges, quality = _solve_grid(tiles, valid, cells, rows, measured, step)
    if rechecks:
        quality["turn_rechecks"] = [{"row": row, "columns": cols} for row, cols in rechecks.items()]
    if max(x for x, _ in origins) + w > canvas_limit[0] or max(y for _, y in origins) + h > canvas_limit[1]:
        raise GridAlignmentError("拼接范围超出画布上限")
    model = model or SeaModel.perimeter(raw, cells)
    # A fixed black box would create false matches. Measure on the in-memory
    # views first, then reject even partial bilinear samples from UID regions.
    private = None
    if private_mask is not None:
        if private_mask.shape != (h, w):
            raise GridAlignmentError("隐私遮罩与图块尺寸不一致")
        projected = rectify_map_tile(private_mask, rect)
        private = np.where(projected > 0, valid, np.uint8(0))
    canvas, mask, extent = visibility.compose(
        tiles, origins, rows, [(e[0], e[1]) for e in edges], valid=valid,
        private=private, hd=True, model=model,
    )
    x1, y1, x2, y2 = largest_valid_rect(extent)
    retained = (x2 - x1) * (y2 - y1) / mask.size
    if retained < .85:
        raise GridAlignmentError(f"无缺口矩形仅覆盖画布的 {retained:.1%}，请检查边缘或缺失区域")
    image = np.ascontiguousarray(canvas[y1:y2, x1:x2])
    if np.mean((image.max(axis=2) <= 6) & (mask[y1:y2, x1:x2] != 0)) > .002:
        raise GridAlignmentError("拼接内部存在未覆盖的黑色区域")
    quality["before_south_xyxy"] = [x1, y1, x2, y2]
    quality["step_px"] = list(step)
    quality["cells"] = [list(cell) for cell in cells]
    offsets = [(0, 0)] + [(x - a, y - b) for (a, b), (x, y) in zip(origins, origins[1:])]
    quality["offsets_px"] = offsets
    for axis, length, label in ((0, w, "horizontal"), (1, h, "vertical")):
        deltas = [abs(d[axis]) for d in offsets if abs(d[axis]) > abs(d[1-axis])]
        if deltas:
            quality[label + "_overlap"] = round(max(0., 1 - float(np.median(deltas)) / length), 4)
    covered_bottom = y2
    if south is not None:
        image, inset, filled = south.extend(image, origins, rect, (x1, y1, x2, y2), model=model)
        added = image.shape[0] - (y2 - y1)
        if added:
            if y2 + added > canvas_limit[1]:
                raise GridAlignmentError("南侧补扫超出画布上限")
            x1 += inset
            x2, y2 = x1 + image.shape[1], y1 + image.shape[0]
            quality.update(south_extension_px=added, interpolated_sea_px=filled)
    if private is not None:
        covered = mask[y1:covered_bottom, x1:x2]
        # The southern strip is below the HUD crop. extend() returns only
        # verified pixels and may trim columns on either side of the image.
        if y2 > covered_bottom:
            covered = np.pad(covered, ((0, y2-covered_bottom), (0, 0)), constant_values=255)
        image, quality["transparent_pixels"] = visibility.transparent_gaps(image, covered)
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
