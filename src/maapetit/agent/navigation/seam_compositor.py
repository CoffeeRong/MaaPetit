"""条带接缝合成：视口明暗校正 + 动态规划接缝 + 兼容区域羽化。

参考 BetterPetitPlanet `MapSeamCompositor`（`FitViewportShading` / `CanopyMask` /
`MinimumSeam` / `FindSeam` / `JoinStrips` / `CompositeRows`）。
"""
from __future__ import annotations

from functools import lru_cache
from typing import Sequence

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_water import SeaModel, open_water
from ._scan_exposure import channel_peak, protected_gain, tile_balance

_SEAM_OFFSETS: tuple[int, ...] = (0, -1, 1, -2, 2)
_SHADING_TERMS = 8
_CANOPY_LO = np.array((26, 97, 80), dtype=np.uint8)
_CANOPY_HI = np.array((46, 255, 255), dtype=np.uint8)


def median(values: Sequence[float]) -> float:
    arr = np.asarray([v for v in values if np.isfinite(v)], dtype=np.float64)
    return float(np.median(arr)) if arr.size else 0.0


def _shading_basis(x: Frame, y: Frame, w: int, h: int) -> Frame:
    """归一化坐标上的 8 项多项式基：`x, y, x², y², x⁴, y⁴, x⁶, x²y²`。"""
    xn = (2.0 * x + 1.0) / float(w) - 1.0
    yn = (2.0 * y + 1.0) / float(h) - 1.0
    x2 = xn * xn
    y2 = yn * yn
    return np.stack([xn, yn, x2, y2, x2 * x2, y2 * y2, x2 * x2 * x2, x2 * y2], axis=-1)


def _shading_gain_field(param: Frame, h: int, w: int) -> Frame:
    field = np.empty((h, w), np.float32)
    for top in range(0, h, 32):
        bottom = min(top+32, h)
        ys, xs = np.mgrid[top:bottom, 0:w]
        basis = _shading_basis(xs.astype(np.float64), ys.astype(np.float64), w, h)
        field[top:bottom] = np.clip(np.exp(-(basis @ param)), 0.84, 1.70)
    return field


def fit_viewport_shading(
    images: Sequence[Frame],
    origins: Sequence[tuple[int, int]],
    pairs: Sequence[tuple[int, int]],
    tile_valid_mask: Frame | None = None,
) -> Frame | None:
    """用重叠区平坦且色度一致像素的对数亮度比拟合 8 项视口明暗场；样本不足 200 时返回 None。"""
    if not images:
        return None
    h, w = images[0].shape[:2]
    stride = max(8, min(h, w) // 30)
    # Sampling needs only the endpoints of a link. Keep the small working
    # set of adjacent links instead of allocating a second copy of the island.
    @lru_cache(maxsize=8)
    def smoothed(index: int) -> Frame:
        return cv2.blur(images[index], (9, 9))

    valid_eroded: MaskBool | None = None
    if tile_valid_mask is not None and tile_valid_mask.shape[:2] == (h, w):
        valid_eroded = cv2.erode((tile_valid_mask > 0).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0

    design_blocks: list[Frame] = []
    resp_blocks: list[Frame] = []

    for i, j in pairs:
        dx = origins[j][0] - origins[i][0]
        dy = origins[j][1] - origins[i][1]
        x1 = max(5, dx + 5)
        x2 = min(w - 5, w + dx - 5)
        y1 = max(5, dy + 5)
        y2 = min(h - 5, h + dy - 5)
        if x1 >= x2 or y1 >= y2:
            continue

        ys = np.arange(y1, y2, stride, dtype=np.int32)
        xs = np.arange(x1, x2, stride, dtype=np.int32)
        if ys.size == 0 or xs.size == 0:
            continue
        yjs = ys - dy
        xjs = xs - dx
        ys_valid = (yjs >= 0) & (yjs < h)
        xs_valid = (xjs >= 0) & (xjs < w)
        ys, yjs = ys[ys_valid], yjs[ys_valid]
        xs, xjs = xs[xs_valid], xjs[xs_valid]
        if ys.size == 0 or xs.size == 0:
            continue

        a = smoothed(i)[np.ix_(ys, xs)].astype(np.float64)
        b = smoothed(j)[np.ix_(yjs, xjs)].astype(np.float64)
        raw_a = images[i][np.ix_(ys, xs)].astype(np.float64)
        raw_b = images[j][np.ix_(yjs, xjs)].astype(np.float64)

        a_level = a.sum(axis=2)
        b_level = b.sum(axis=2)
        ok = (a_level > 45.0) & (b_level > 45.0)
        ok &= (a.max(axis=2) < 250.0) & (b.max(axis=2) < 250.0)

        color_diff = np.max(np.abs(a * b_level[:, :, None] - b * a_level[:, :, None]), axis=2)
        ok &= color_diff <= 0.017 * a_level * b_level
        ok &= np.max(np.abs(a - raw_a), axis=2) < 7.0
        ok &= np.max(np.abs(b - raw_b), axis=2) < 7.0
        if valid_eroded is not None:
            ok &= valid_eroded[np.ix_(ys, xs)] & valid_eroded[np.ix_(yjs, xjs)]
        if not np.any(ok):
            continue

        gy, gx = np.nonzero(ok)
        xa = xs[gx].astype(np.float64)
        ya = ys[gy].astype(np.float64)
        xb = xjs[gx].astype(np.float64)
        yb = yjs[gy].astype(np.float64)
        design_blocks.append(_shading_basis(xa, ya, w, h) - _shading_basis(xb, yb, w, h))
        resp_blocks.append(np.log(a_level[gy, gx] / b_level[gy, gx]))

    smoothed.cache_clear()
    if not resp_blocks:
        return None
    design_arr = np.concatenate(design_blocks, axis=0)
    resp_arr = np.concatenate(resp_blocks, axis=0)
    design_blocks.clear()
    resp_blocks.clear()
    n = int(resp_arr.size)
    if n < 200:
        return None

    weights = np.ones(n, dtype=np.float64)
    param = np.zeros(_SHADING_TERMS, dtype=np.float64)
    reg = max(0.01, n * 1e-6)

    for _ in range(5):
        wd = design_arr * weights[:, None]
        normal = wd.T @ design_arr
        normal += np.eye(_SHADING_TERMS) * reg
        rhs = wd.T @ resp_arr
        try:
            param = np.linalg.solve(normal, rhs)
        except np.linalg.LinAlgError:
            return None
        residuals = np.abs(resp_arr - design_arr @ param)
        weights = np.minimum(1.0, 0.022 / np.maximum(residuals, 1e-6))

    return _shading_gain_field(param, h, w)


def _apply_gain(
    image: Frame, gain: Frame | None, *, protect_highlights: bool = False, balance: Frame | None = None,
) -> Frame:
    if gain is None and balance is None:
        return image
    out = image.astype(np.float32)
    if gain is not None:
        field = protected_gain(image, gain) if protect_highlights else gain
        out *= field[:, :, None]
    if balance is not None:
        out *= balance
        out *= (255. / np.maximum(channel_peak(out), 255.))[:, :, None]
    np.rint(out, out=out)
    return np.clip(out, 0, 255, out=out).astype(np.uint8)


def _canopy_mask(image: Frame, planar: bool, *, downsampled: bool = False, lawn: bool = False) -> Frame:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    if planar:
        # 暮色下积雪和沙地偏黄。将成片暖色地面判成树冠会把接缝挤到视口暗角。
        green = cv2.inRange(hsv, np.array((32, 97, 80), np.uint8), np.array((64, 255, 255), np.uint8))
        # A contiguous patch spanning several crowns is grass or shallow water,
        # not a single object the seam must detour around.
        _, labels, stats, _ = cv2.connectedComponentsWithStats(green)
        diameter = 44 if downsampled else 88
        compact = np.maximum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]) <= diameter
        compact[0] = False
        isolated = (compact[labels] * 255).astype(np.uint8)
        # A night canopy often touches grass of the same hue. Its lit top
        # and shaded foot still have local contrast, even on blue-green land.
        if downsampled or not lawn:
            return isolated
        green = cv2.inRange(hsv, np.array((46, 97, 80), np.uint8), np.array((85, 255, 255), np.uint8))
        window = 25
        relief = cv2.morphologyEx(hsv[:, :, 2], cv2.MORPH_GRADIENT, np.ones((window, window), np.uint8))
        leaf = (green != 0) & (relief >= 47)
        return cv2.bitwise_or(isolated, cv2.dilate(leaf.astype(np.uint8) * 255, np.ones((5, 5), np.uint8)))
    return cv2.inRange(hsv, _CANOPY_LO, _CANOPY_HI)


def _minimum_seam(cost: Frame) -> Frame:
    """逐行 DP 求最小代价接缝路径，`cost` 形状 `(h, w)`，返回每行的列索引。"""
    h, w = cost.shape
    previous = cost[0].astype(np.float32).copy()
    parents = np.zeros((h, w), dtype=np.int8)

    for y in range(1, h):
        best = np.full(w, np.inf, dtype=np.float32)
        best_step = np.zeros(w, dtype=np.int8)
        for d in _SEAM_OFFSETS:
            if d == 0:
                cand = previous.copy()
            else:
                cand = np.full(w, np.inf, dtype=np.float32)
                if d > 0:
                    cand[:-d] = previous[d:]
                else:
                    cand[-d:] = previous[:d]
            cand = cand + np.float32(abs(d) * 0.8)
            better = cand < best
            best = np.where(better, cand, best)
            best_step = np.where(better, np.int8(d), best_step)
        previous = cost[y].astype(np.float32) + best
        parents[y] = best_step

    seam = np.zeros(h, dtype=np.int32)
    seam[h - 1] = int(np.argmin(previous))
    for y in range(h - 1, 0, -1):
        seam[y - 1] = max(0, min(w - 1, seam[y] + int(parents[y, seam[y]])))
    return seam


def _find_seam(a: Frame, b: Frame, *, planar: bool = False) -> Frame:
    """在半分辨率重叠区搜索中心偏置 + 避树冠 DP 接缝，并线性插值回全分辨率。"""
    h, w = a.shape[:2]
    sw, sh = (w + 1) // 2, (h + 1) // 2
    a_small = cv2.resize(a, (sw, sh), interpolation=cv2.INTER_AREA)
    b_small = cv2.resize(b, (sw, sh), interpolation=cv2.INTER_AREA)

    diff = cv2.absdiff(a_small, b_small)
    kernel3 = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    grad_a = cv2.morphologyEx(a_small, cv2.MORPH_GRADIENT, kernel3)
    grad_b = cv2.morphologyEx(b_small, cv2.MORPH_GRADIENT, kernel3)

    raw_cost = diff.max(axis=2).astype(np.float32) + 0.6 * np.maximum(
        grad_a.max(axis=2), grad_b.max(axis=2),
    ).astype(np.float32)
    object_cost = cv2.GaussianBlur(raw_cost, (0, 0), 1.4)

    canopy = cv2.bitwise_or(
        _canopy_mask(a_small, planar, downsampled=True), _canopy_mask(b_small, planar, downsampled=True),
    )
    crowns = cv2.dilate(canopy, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))

    t = np.linspace(-1.0, 1.0, sw) if sw > 1 else np.zeros(1)
    center_cost = (22.0 * t * t).astype(np.float32)
    total = object_cost + center_cost[None, :] + np.where(crowns > 0, 95.0, 0.0).astype(np.float32)

    seam_small = _minimum_seam(total)
    fy = (np.arange(h) + 0.5) * sh / float(h) - 0.5
    idx0 = np.clip(np.floor(fy).astype(np.int32), 0, sh - 1)
    idx1 = np.clip(idx0 + 1, 0, sh - 1)
    frac = np.clip(fy - np.floor(fy), 0.0, 1.0)
    val = seam_small[idx0] * (1.0 - frac) + seam_small[idx1] * frac
    return ((val + 0.5) * w / float(sw) - 0.5).astype(np.float32)


def _align_crossings(a: Frame, b: Frame, common: Frame) -> None:
    """Compensate local lateral parallax where one row meets the next.

    Rows are transposed here. Estimate lateral shift from long edges crossing
    the overlap, then fade each correction back to zero at the outside edge.
    """
    height, width = a.shape[:2]
    if width < 80 or height < 160:
        return
    limit = min(12, width // 8)
    x0, x1 = width // 8, width - width // 8

    def profile(image: Frame) -> Frame:
        gray = cv2.cvtColor(image[:, x0:x1], cv2.COLOR_BGR2GRAY)
        return cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)

    left, right = profile(a), profile(b)
    samples = []
    for y in range(48, height-47, 28):
        ref = left[y-32:y+32]
        test = right[y-32-limit:y+32+limit]
        if ref.std() < 12:
            continue
        score = cv2.matchTemplate(test, ref, cv2.TM_CCORR_NORMED)[:, 0]
        peak = int(np.argmax(score))
        if peak in (0, 2*limit) or score[peak] < .6:
            continue
        rival = score.copy()
        rival[max(0, peak-2):peak+3] = 0
        if score[peak] - rival.max() < .06:
            continue
        samples.append((y, peak-limit))
    if len(samples) < 2:
        return
    pos, shift = np.asarray(samples).T
    dy = np.interp(np.arange(height), pos, shift)
    # Do not bridge unmeasured areas or sample across missing coverage.
    gaps = np.ones((height, 1), np.uint8)
    gaps[pos] = 0
    dy[cv2.distanceTransform(gaps, cv2.DIST_L1, 3)[:, 0] > 60] = 0
    dy = cv2.GaussianBlur(dy.astype(np.float32)[:, None], (1, 31), 6)
    yy, xx = np.indices((height, width), dtype=np.float32)
    support = cv2.erode(common, np.ones((2*limit+3, 1), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=(0,))
    t = xx / (width-1)
    for tile, offset in ((a, -t), (b, 1-t)):
        safely_shifted = np.where(support > 0, yy + dy * offset, yy)
        tile[:] = cv2.remap(tile, xx, safely_shifted, cv2.INTER_LINEAR)


def _blend_sea(
    a: Frame, b: Frame, usable_a: MaskBool, usable_b: MaskBool, mix: Frame,
    *, model: SeaModel | None = None, horizontal: bool = False, lawn: bool = False,
) -> None:
    """按两侧的实际覆盖距离过渡暗角。只调整共同海面，不越过码头、海滩或 HUD。"""
    if not np.any(cv2.absdiff(a, b) > 14):
        return
    sea_a = open_water(a, model=model, continuous_shore=True)
    sea_b = open_water(b, model=model, continuous_shore=True)
    sea = (sea_a | ~usable_a) & (sea_b | ~usable_b)
    if not np.any(sea_a & sea_b):
        return
    # 转置后的行条带从左向右相接。透视裁切使每一列的实际重叠宽度不同。
    da = cv2.distanceTransform(np.pad(usable_a.astype(np.uint8), ((0, 0), (0, 1))), cv2.DIST_L2, 3)[:, :-1]
    db = cv2.distanceTransform(np.pad(usable_b.astype(np.uint8), ((0, 0), (1, 0))), cv2.DIST_L2, 3)[:, 1:]
    t = db / np.maximum(da + db, 1.)
    if horizontal:
        # Long horizontal overlaps include both dark corners. Cross-fade near
        # their midpoint where the two views have comparable exposure.
        t = np.clip((t - .25) * 2., 0., 1.)
    if lawn:
        # When lawn and sea share the same hue, only smooth, untextured
        # water may override a foreground seam.
        kernel = np.ones((9, 9), np.uint8)
        for view in (a, b):
            gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
            sea &= cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, kernel) < 26
    distance = cv2.distanceTransform(sea.astype(np.uint8), cv2.DIST_L2, 3)
    strength = np.clip((distance - 3.) / 12., 0., 1.)
    mix[:] = mix + strength * (t * t * (3. - 2. * t) - mix)


def _smooth_surface(view: Frame, kernel: Frame) -> MaskBool:
    # Flat shore, snow and shallows can be feathered despite a lighting
    # difference. Keep the object boundaries and high gradients sharp.
    hsv = cv2.cvtColor(view, cv2.COLOR_BGR2HSV)
    tone = (hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 78) & (hsv[:, :, 2] >= 75)
    gradient = cv2.morphologyEx(view, cv2.MORPH_GRADIENT, kernel)
    return tone & (channel_peak(gradient) <= 18)


def _join_strips(
    strips: Sequence[Frame],
    starts: Sequence[int],
    spans: Sequence[tuple[int, int]],
    strip_masks: Sequence[Frame] | None = None,
    *, planar: bool = False, lawn: bool = False, align_crossings: bool = False, model: SeaModel | None = None,
) -> tuple[Frame, Frame]:
    """按 `starts`/`spans` 拼接条带，重叠区执行 DP 接缝与兼容区 smoothstep 羽化（自动跳过并修补 HUD 掩膜空洞）。"""
    h, tile_w = strips[0].shape[:2]
    w = int(max(starts)) + tile_w
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    coverage = np.zeros((h, w), dtype=np.uint8)

    y1, y2 = spans[0]
    if strip_masks is not None:
        m0 = strip_masks[0][y1:y2] > 0
        cv2.copyTo(strips[0][y1:y2], m0.view(np.uint8), canvas[y1:y2, starts[0] : starts[0] + tile_w])
        coverage[y1:y2, starts[0] : starts[0] + tile_w][m0] = 255
    else:
        canvas[y1:y2, starts[0] : starts[0] + tile_w] = strips[0][y1:y2]
        coverage[y1:y2, starts[0] : starts[0] + tile_w] = 255

    kernel7 = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))

    for i in range(1, len(strips)):
        a, b = strips[i - 1], strips[i]
        if align_crossings:
            b = b.copy()
        start_a, start_b = int(starts[i - 1]), int(starts[i])
        y1, y2 = spans[i]
        common_y1 = max(y1, spans[i - 1][0])
        common_y2 = min(y2, spans[i - 1][1])

        left = max(start_b, start_a + tile_w // 2)
        right = min(start_a + tile_w, start_b + (tile_w + 1) // 2)
        if align_crossings and 0 < right - left < tile_w // 3:
            # A clamped southern pan can be far shorter than the pier is wide.
            # Use the true overlap for edge alignment and allow the seam to
            # skirt the roof instead of cutting through a narrow central band.
            middle = (left + right) // 2
            left = max(start_b, middle - tile_w // 4)
            right = min(start_a + tile_w, middle + tile_w // 4)
        seam = np.full(y2 - y1, (left + right) * 0.5, dtype=np.float32)

        if left < right and common_y1 < common_y2:
            sub_a = canvas[common_y1:common_y2, left:right]
            sub_b = b[common_y1:common_y2, left - start_b : right - start_b]
            if sub_a.size and sub_b.size and sub_a.shape == sub_b.shape:
                if align_crossings and strip_masks is not None:
                    both = cv2.bitwise_and(
                        coverage[common_y1:common_y2, left:right],
                        strip_masks[i][common_y1:common_y2, left - start_b:right - start_b],
                    )
                    _align_crossings(sub_a, sub_b, both)
                local = _find_seam(sub_a, sub_b, planar=planar)
                seam[common_y1 - y1 : common_y2 - y1] = left + local

        gx = start_b + np.arange(tile_w)
        cov_slice = coverage[y1:y2, start_b : start_b + tile_w]
        prev_cov = cov_slice.copy()
        prev_canvas = canvas[y1:y2, start_b : start_b + tile_w].copy() if strip_masks is not None else None
        mb = (strip_masks[i][y1:y2] > 0) if strip_masks is not None else None
        take = (gx[None, :] >= seam[:, None]) | (cov_slice == 0)
        if mb is not None:
            take &= mb
        target = canvas[y1:y2, start_b : start_b + tile_w]
        cv2.copyTo(b[y1:y2], take.view(np.uint8), target)
        if mb is not None:
            cov_slice[take] = 255
        else:
            coverage[y1:y2, start_b : start_b + tile_w] = 255

        radius = min(70, (start_b - start_a) // 3)
        if radius < 2 or common_y1 >= common_y2:
            continue
        lo_x = max(start_b, int(np.min(seam)) - radius)
        hi_x = min(start_a + tile_w, int(np.max(seam)) + radius + 1)
        if planar:
            lo_x, hi_x = start_b, start_a + tile_w
        if lo_x >= hi_x:
            continue

        fw, fh = hi_x - lo_x, common_y2 - common_y1
        aa = (
            prev_canvas[common_y1 - y1 : common_y2 - y1, lo_x - start_b : lo_x - start_b + fw]
            if prev_canvas is not None
            else a[common_y1:common_y2, lo_x - start_a : lo_x - start_a + fw]
        )
        bb = b[common_y1:common_y2, lo_x - start_b : lo_x - start_b + fw]
        if aa.shape[:2] != (fh, fw) or bb.shape[:2] != (fh, fw):
            continue
        diff_max = channel_peak(cv2.absdiff(aa, bb)).astype(np.float32)
        compat_raw = np.clip((33.0 - diff_max) / 19.0, 0.0, 1.0).astype(np.float32)
        if planar:
            flat = _smooth_surface(aa, kernel7) & _smooth_surface(bb, kernel7)
            compat_raw[flat & (diff_max < 50)] = 1.
        compat = cv2.erode(compat_raw, kernel7)
        canopy_union = cv2.bitwise_or(_canopy_mask(aa, planar, lawn=lawn), _canopy_mask(bb, planar, lawn=lawn))
        comp = np.where(canopy_union != 0, 0.0, compat).astype(np.float32)

        seam_rows = seam[common_y1 - y1 : common_y2 - y1][:, None]
        gxs = (lo_x + np.arange(fw))[None, :]
        dist = gxs - seam_rows
        t = np.clip((dist + radius) / (2.0 * radius), 0.0, 1.0)
        smooth = t * t * (3.0 - 2.0 * t)
        mix = ((dist >= 0).astype(np.float32)) * (1.0 - comp) + smooth.astype(np.float32) * comp
        if planar and mb is not None:
            region = np.s_[common_y1 - y1 : common_y2 - y1, lo_x - start_b : lo_x - start_b + fw]
            _blend_sea(aa, bb, prev_cov[region] > 0, mb[region], mix, model=model, horizontal=not align_crossings, lawn=lawn)
            # A cool lawn can fall into the sea-colour model. Keep the
            # chosen foreground from the seam on textured, vegetated areas.
            if lawn:
                protected = canopy_union != 0
                mix[protected] = (dist[protected] >= 0).astype(np.float32)
        delta = np.subtract(bb, aa, dtype=np.float32)
        delta *= mix[:, :, None]
        delta += aa
        np.rint(delta, out=delta)
        blended = np.clip(delta, 0, 255, out=delta).astype(np.uint8)
        if mb is not None:
            both_ok = (prev_cov[common_y1 - y1 : common_y2 - y1, lo_x - start_b : lo_x - start_b + fw] > 0) & (
                mb[common_y1 - y1 : common_y2 - y1, lo_x - start_b : lo_x - start_b + fw]
            )
            dst_blend = canvas[common_y1:common_y2, lo_x : lo_x + fw]
            cv2.copyTo(blended, both_ok.view(np.uint8), dst_blend)
        else:
            canvas[common_y1:common_y2, lo_x : lo_x + fw] = blended

    return canvas, coverage


def _has_lawn(images: Sequence[Frame]) -> bool:
    # Measure the scene once. Scattered crowns on snow do not form a lawn.
    sample = np.vstack([view[::12, ::12] for view in images])
    hsv = cv2.cvtColor(sample, cv2.COLOR_BGR2HSV)
    grass = cv2.inRange(hsv, np.array((38, 93, 60), np.uint8), np.array((66, 255, 255), np.uint8))
    return np.count_nonzero(grass) >= .16 * grass.size


def composite_rows(
    images: Sequence[Frame],
    origins: Sequence[tuple[int, int]],
    row_ids: Sequence[Sequence[int]],
    pairs: Sequence[tuple[int, int]],
    tile_valid_mask: Frame | None = None,
    *, protect_highlights: bool = False, skip_blank_pixels: bool = False, align_rows: bool = False, model: SeaModel | None = None,
) -> tuple[Frame, Frame]:
    """先逐行横向接缝合成条带，再转置复用同一套逻辑竖向合成整图。"""
    if not images:
        raise ValueError("empty tile list")
    h, w = images[0].shape[:2]
    use_mask = tile_valid_mask if (tile_valid_mask is not None and tile_valid_mask.shape[:2] == (h, w)) else None
    gain = fit_viewport_shading(images, origins, pairs, tile_valid_mask=use_mask)
    balance = tile_balance(images, origins, pairs, use_mask, gain) if protect_highlights else None
    width = int(max(o[0] for o in origins)) + w

    lawn = align_rows and _has_lawn(images)
    sorted_rows = sorted(row_ids, key=lambda ids: origins[ids[0]][1])
    strips: list[Frame] = []
    v_masks: list[Frame] = []
    starts: list[int] = []
    spans: list[tuple[int, int]] = []

    for ids in sorted_rows:
        ordered = sorted(ids, key=lambda i: origins[i][0])
        left = origins[ordered[0]][0]
        right = origins[ordered[-1]][0] + w
        row_tiles = [
            _apply_gain(images[idx], gain, protect_highlights=protect_highlights,
                        balance=balance[idx] if balance is not None else None)
            for idx in ordered
        ]
        row_starts = [origins[idx][0] - left for idx in ordered]
        row_spans = [(0, h)] * len(ordered)
        row_masks = [use_mask] * len(ordered) if use_mask is not None else None
        if skip_blank_pixels and use_mask is not None:
            # 对单张视口的黑色缺口，优先使用相邻视口实拍像素，不能跨缺口羽化。
            lower, upper = np.zeros(3, np.uint8), np.full(3, 6, np.uint8)
            row_masks = [cv2.bitwise_and(use_mask, cv2.bitwise_not(cv2.inRange(t, lower, upper))) for t in row_tiles]
        strip, strip_cov = _join_strips(row_tiles, row_starts, row_spans, strip_masks=row_masks, planar=align_rows, model=model, lawn=lawn)
        padded = np.zeros((width, h, 3), dtype=np.uint8)
        padded[left:right] = np.transpose(strip, (1, 0, 2))
        strips.append(padded)
        if use_mask is not None:
            pm = np.zeros((width, h), dtype=np.uint8)
            pm[left:right] = strip_cov.T
            v_masks.append(pm)
        starts.append(origins[ids[0]][1])
        spans.append((left, right))

    v_canvas, v_cov = _join_strips(
        strips, starts, spans, strip_masks=v_masks if use_mask is not None else None,
        planar=align_rows, align_crossings=align_rows, model=model, lawn=lawn,
    )
    return np.ascontiguousarray(np.transpose(v_canvas, (1, 0, 2))), np.ascontiguousarray(v_cov.T)


__all__ = ["composite_rows", "fit_viewport_shading", "median"]
