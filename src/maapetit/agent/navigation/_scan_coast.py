"""Recover the scan-to-world correspondence before any navigation data is published."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool, U8Array
from ._panorama_water import SeaModel, open_water


_DEFAULT_SAND = (75, 195)


@dataclass(frozen=True, slots=True)
class CoastFit:
    matrix: Frame
    beach_iou: float
    diagnostics: dict[str, float | str]


def _island(mask: U8Array) -> U8Array:
    """Keep the mainland and fill inland ponds. Offshore rocks are not shoreline anchors."""
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    result = np.zeros_like(mask)
    if contours:
        cv2.drawContours(result, [max(contours, key=cv2.contourArea)], -1, (1,), -1)
    return result


def _silhouette(image: Frame, model: SeaModel | None, *, verify_dock: bool) -> tuple[U8Array, U8Array]:
    water = open_water(image, model=model, continuous_shore=True)
    hue, sat, value = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    shallows = (hue >= 38) & (hue <= 126) & (sat >= 48) & (value >= 10)
    land = (~(water | shallows)).astype(np.uint8)
    land = _island(cv2.morphologyEx(land, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)).astype(np.uint8, copy=False))
    # Supplemental water may confirm the pier, never reshape the fitted island.
    if verify_dock and model is not None:
        water |= model.connected_shallows(image) & (land == 0)
    return land, water.astype(np.uint8)


def _inner_rim(land: U8Array) -> MaskBool:
    width = max(5, 2 * (min(land.shape)//50) + 1)
    return land > cv2.erode(land, np.ones((width, width), np.uint8))


def _sand_band(hsv: Frame, land: U8Array) -> tuple[int, int]:
    # Sample sand just inside the outer contour. Inland snow changes colour at
    # sunset, so estimating a threshold from the whole island is biased.
    hue, sat, value = cv2.split(hsv)
    rim = _inner_rim(land)
    support = rim & (hue >= 15) & (hue <= 29) & (value >= 120) & (sat >= 50) & (sat < 225)
    if np.count_nonzero(support) < max(64, int(rim.sum() * .3)):
        return _DEFAULT_SAND
    # Pale sand can fall below 70 at night. A fixed upper bound also
    # connects a yellow pier to the ring through its narrow walkway.
    # Use the upper Tukey fence to reject saturated outliers even when
    # the pier itself occupies a substantial fraction of the rim.
    q1, center, q3 = np.percentile(sat[support], (25, 50, 75))
    low = int(np.clip(center - 27, 50, 150))
    high = min(max(195, low + 55), int(q3 + max(10., 1.5 * (q3 - q1))))
    return low, high


def _dock(beach: MaskBool, terrain: Frame | None) -> U8Array | None:
    if terrain is None or terrain.shape != beach.shape:
        return None
    heights = terrain[beach & np.isfinite(terrain)]
    if not heights.size:
        return None
    # A pier continues above the beach plane south of the last sand cell.
    # Submerged, traversable tidal flats also have finite navmesh elevations.
    land = (terrain > float(np.median(heights)) + .04) & np.isfinite(terrain)
    land[:np.nonzero(beach)[0].max()+2] = False
    count, labels, stats, _ = cv2.connectedComponentsWithStats(land.astype(np.uint8))
    if count < 2:
        return None
    index = 1 + int(np.argmax(stats[1:, 4]))
    _, _, w, h, area = stats[index]
    if area < 16 or h < 5 or w < 3 or w > beach.shape[1] * .3:
        return None
    return (labels == index).astype(np.uint8)


def _dock_support(
    land: U8Array, water: U8Array, pier: U8Array, hsv: Frame, matrix: Frame,
) -> tuple[float, float, float, int]:
    # Test the eroded center, the seaward end and both narrow strips of
    # open water. A southern stretch of sand alone cannot confirm a pier.
    core = cv2.erode(pier, np.ones((5, 5), np.uint8)) > 0
    if not core.any():
        return 0., 0., 0., 0
    x, y, w, h = cv2.boundingRect(pier)
    width = max(3, w//4)
    lo, hi = y+h//3, y+h
    if x < width or x+w+width > water.shape[1]:
        return 0., 0., 0., 0
    end = core.copy()
    end[:y + 3*h//4] = False
    beyond = water[hi:hi+6, x:x+w]
    if not end.any() or beyond.shape[0] < 6:
        return 0., 0., 0., 0
    visible = min(float(land[core].mean()), float(land[end].mean()))
    support, extra = 1., 0
    for start in (x-width, x+w):
        side = water[lo:hi, start:start+width]
        share = float(side.mean())
        if .25 <= share < .70:
            # A cast shadow is only interpretable next to measured open
            # water on that same side and row. It cannot certify the tip,
            # the opposite side, a hole or a strip of measured land.
            cols, rows = np.meshgrid(np.arange(start, start+width), np.arange(lo, hi))
            xx = matrix[0, 0]*cols + matrix[0, 1]*rows + matrix[0, 2]
            yy = matrix[1, 0]*cols + matrix[1, 1]*rows + matrix[1, 2]
            colors = cv2.remap(hsv, xx.astype(np.float32), yy.astype(np.float32), cv2.INTER_NEAREST)
            shade = cv2.inRange(colors, np.array([37, 115, 26], np.uint8), np.array([65, 255, 128], np.uint8)) > 0
            open_edge = side[:, :width//3] if start < x else side[:, -(width//3):]
            shade &= (open_edge.mean(axis=1) >= .6)[:, None]
            count = int(np.sum(shade & (side == 0) & (land[lo:hi, start:start+width] == 0)))
            share += count / side.size
            extra += count
        support = min(support, share)
    return visible, support, float(beyond.mean()), extra


def _overlap(source: U8Array, reference: U8Array, matrix: Frame) -> float:
    mask = cv2.warpAffine(
        source, matrix, (reference.shape[1], reference.shape[0]),
        flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
    ) > 0
    return float(np.count_nonzero(mask & (reference > 0))) / max(1, np.count_nonzero(mask | (reference > 0)))


def _sand(
    hsv: Frame, band: tuple[int, int], width: int, *, hue: tuple[int, int] = (15, 29), floor: int = 105,
) -> U8Array:
    low, high = band
    sand = cv2.inRange(hsv, np.array([hue[0], low, floor], np.uint8), np.array([hue[1], high, 255], np.uint8))
    kernel = np.ones((width, width), np.uint8)
    return cv2.morphologyEx(sand, cv2.MORPH_CLOSE, kernel).astype(np.uint8, copy=False)


def _sunlit_sand(hsv: Frame, land: U8Array) -> tuple[U8Array, dict[str, float | str]] | None:
    """Learn a single colour range from the visible rim, independently of the target mask."""
    samples = hsv[_inner_rim(land)]
    h, s, v = samples.T
    # Snow is nearly achromatic. The pier and its reflections can be much more
    # saturated than sand. Neither may supply most of the training samples.
    warm = (h >= 6) & (h <= 34) & (s >= 25) & (s <= 150) & (v >= 120)
    if np.count_nonzero(warm) < max(64, len(samples) * .5):
        return None
    q1, q3 = np.percentile(samples[warm], (25, 75), axis=0)
    if q1[2] < 150 or q3[1] > 120:
        return None
    spread = 1.5 * np.maximum(q3 - q1, (2., 6., 8.))
    low = np.floor(np.maximum(q1 - spread, (6., 25., 105.))).astype(int)
    high = np.ceil(np.minimum(q3 + spread, (34., 150., 255.))).astype(int)
    hue = int(low[0]), int(high[0])
    sat = int(low[1]), int(high[1])
    mask = _sand(hsv, sat, 3, hue=hue, floor=int(low[2]))
    return mask, dict(sand_source="visible_rim", sand_min=sat[0], sand_max=sat[1],
                      hue_min=hue[0], hue_max=hue[1], value_min=int(low[2]))


def _large_arcs(sand: U8Array, area: int, exclusion: MaskBool | None) -> U8Array:
    if exclusion is not None:
        sand[exclusion] = 0
    _, labels, stats, _ = cv2.connectedComponentsWithStats(sand)
    arcs = stats[:, cv2.CC_STAT_AREA] >= max(12., area * .01)
    arcs[0] = False
    return arcs[labels].astype(np.uint8)


def _beach_mask(image: Frame, band: tuple[int, int]) -> U8Array | None:
    width = min(15, max(3, round(min(image.shape[:2]) / 500) * 2 + 1))
    mask = _sand(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), band, width)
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
    if min(w, h, a, b) == 0:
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
    score = _coast_score(scan, reference, matrix)
    return (matrix.astype(np.float64), score) if score is not None else None


def _coast_score(scan: U8Array, reference: U8Array, matrix: Frame) -> float | None:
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
    return iou


def _shifted_strip(land: U8Array, reference: U8Array) -> bool:
    """Look for the same residual on both shores after fitting the global transform.

    At three samples per cell, a coherent error over one cell is unsafe.
    A pier or narrow point is a single landmark. Ignore those, as well as
    bends in the reference, before comparing three-cell median offsets.
    """
    samples = 3
    span = 3 * samples
    margin = span // 2
    windows = np.lib.stride_tricks.sliding_window_view
    for observed, target in ((land, reference), (land.T, reference.T)):
        half = observed.shape[1] // 2
        present = (observed.sum(axis=1) >= half) & (target.sum(axis=1) >= half)
        stable = windows(present, span + 2*margin).all(axis=1)
        offsets = []
        for side in (1, -1):
            rim = target[:, ::side].argmax(axis=1)
            stable &= np.ptp(windows(rim, span + 2*margin), axis=1) <= 2*samples
            delta = side * (observed[:, ::side].argmax(axis=1) - rim)
            offsets.append(np.median(windows(delta, span), axis=1)[margin:-margin])
        first, last = offsets
        if np.any(stable & (first*last > 0) & (np.minimum(np.abs(first), np.abs(last)) > samples)):
            return True
    return False


def _verify_geometry(
    matrix: Frame, land: U8Array, water: U8Array, reference: U8Array, dock: U8Array,
    log_fn: Callable[[str], None] | None, south: MaskBool | None, hsv: Frame,
) -> dict[str, float | str] | None:
    height, width = land.shape
    def align(mask: U8Array) -> U8Array:
        return cv2.warpAffine(mask, matrix, (width, height),
                              flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP).astype(np.uint8, copy=False)

    # Outside the frame both masks are zero. Empty padding cannot stand in for
    # observed water, even with a good fit over the main island.
    overlap = _overlap(land, reference, matrix)
    fresh = 0
    aligned = align(water)
    if south is not None and south.shape == ((height+7)//8, width):
        # Only the six samples beyond the tip may use evidence outside the
        # display rectangle. Interior votes, dock coverage and flanks stay fixed.
        x, y, w, h = cv2.boundingRect(dock)
        if y+h+6 <= height:
            col, row = np.meshgrid(np.arange(x, x+w), np.arange(y+h, y+h+6))
            xx = np.rint(matrix[0, 0]*col + matrix[0, 1]*row + matrix[0, 2]).astype(int)
            yy = np.rint(matrix[1, 0]*col + matrix[1, 1]*row + matrix[1, 2]).astype(int) - height
            valid = (xx >= 0) & (xx < width) & (yy >= 0) & (yy < south.shape[0])
            votes = south[yy[valid], xx[valid]]
            fresh = int(votes.sum())
            aligned[row[valid], col[valid]] |= votes.astype(np.uint8)
    shoreline = align(land)
    if _shifted_strip(shoreline, reference):
        if log_fn:
            log_fn("相对两岸的轮廓在同一处出现持续错位，保留实景图。")
        return None
    core, flanks, beyond, shadow = _dock_support(shoreline, aligned, dock, hsv, matrix)
    if overlap < .90 or core < .80 or flanks < .70 or beyond < .35:
        if log_fn:
            log_fn(f"配准候选未通过复核，陆地重合 {overlap:.1%}、码头覆盖 {core:.1%}、"
                   f"较弱一侧海水 {flanks:.1%}、末端外侧海水 {beyond:.1%}。")
        return None
    return {"land_iou": round(overlap, 4), "dock_cover": round(core, 4),
            "dock_flanks": round(flanks, 4), "dock_beyond": round(beyond, 4),
            **({"shadow_samples": shadow} if shadow else {}),
            **({"outer_water_samples": fresh} if fresh else {})}


def fit_coast(
    image: Frame, beach: MaskBool, terrain: Frame | None, *, log_fn: Callable[[str], None] | None = None,
    south: MaskBool | None = None,
) -> CoastFit | None:
    """Estimate camera geometry at three samples per terrain cell. Never use pose priors as observations."""
    size = (beach.shape[1] * 3, beach.shape[0] * 3)
    def as_grid(mask: Frame) -> U8Array:
        return cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST).astype(np.uint8, copy=False)

    ref = as_grid(beach.astype(np.uint8))
    small = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    pier = _dock(beach, terrain)
    model = SeaModel.perimeter([small], [(0, 0)])
    land, water = _silhouette(small, model, verify_dock=pier is not None)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    saturation = _sand_band(hsv, land)
    dock = as_grid(pier) if pier is not None else None
    reference = _island(ref)
    if dock is not None:
        reference |= dock

    for limits in dict.fromkeys((saturation, _DEFAULT_SAND)):
        raw = _beach_mask(image, limits)
        if raw is None:
            continue
        obs = as_grid(raw)
        match = _fit(obs, ref)
        if match is None:
            continue
        matrix, score = match
        # Older inland-only scans have no visible outer sea or pier. The
        # silhouette is informative only where the camera observes open water.
        if dock is None and water.mean() >= .05 and _overlap(land, reference, matrix) < .90:
            continue
        checks = _verify_geometry(matrix, land, water, reference, dock, log_fn, south, hsv) if dock is not None else {}
        if checks is not None:
            return CoastFit(matrix, score, dict(checks, anchor="beach", sand_min=limits[0], sand_max=limits[1]))

    # A fragmented ring cannot be matched by its largest component. Register
    # the full silhouette with the pier, then independently require south-coast
    # sand, water on both sides of the pier and a visible pier tip.
    if dock is None:
        return None
    # The main island can merge with a reflection that runs out to the
    # frame edge. Remove that ambiguity from both contour and sand before
    # fitting. Keep the original observed water for all three pier tests.
    exclusion = None
    ambiguous = 0
    if model and (land[[0, -1], :].any() or land[:, [0, -1]].any()):
        tint = model.coastal_ambiguity(small)
        ambiguous = int(np.count_nonzero(tint & (land > 0)))
        if ambiguous:
            exclusion = tint
            land = _island(((land > 0) & ~tint).astype(np.uint8))
            saturation = _sand_band(hsv, land)
    shape = _fit(land, reference)
    if shape is None:
        if log_fn:
            log_fn("岛屿外轮廓和海滩均未能与地形匹配。")
        return None
    matrix, _ = shape
    geometry = _verify_geometry(matrix, land, water, reference, dock, log_fn, south, hsv)
    if geometry is None:
        return None
    # A good fit on the silhouette does not exempt the sand from the same
    # overlap and four directional checks. Keep large disconnected arcs.
    area = int(ref.sum())
    sand = _large_arcs(_sand(hsv, saturation, 3), area, exclusion)
    geometry.update(sand_min=saturation[0], sand_max=saturation[1])
    score = _coast_score(sand, ref, matrix)
    # Freeze the already verified geometry before trying a different colour
    # model. A matching contour alone can never replace four-sided sand.
    if score is None and (sample := _sunlit_sand(hsv, land)) is not None:
        sand = _large_arcs(sample[0], area, exclusion)
        geometry.update(sample[1])
        score = _coast_score(sand, ref, matrix)
        if score is not None and log_fn:
            log_fn(f"已按本次岸边取色复核四向沙滩，重合度 {score:.1%}。")
    if score is None:
        if log_fn:
            log_fn("外轮廓已匹配，但沙滩重合度或四向覆盖不足。")
        return None
    aligned = cv2.warpAffine(sand, matrix, size, flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP) > 0
    _, top, _, height = cv2.boundingRect(ref)
    band = slice(top + 4*height//5, top + height)
    coverage = float(np.count_nonzero(aligned[band] & (ref[band] > 0))) / max(1, int(ref[band].sum()))
    if coverage < .70:
        if log_fn:
            log_fn(f"南岸沙滩覆盖 {coverage:.1%}，未通过复核。")
        return None
    if exclusion is not None:
        geometry["ambiguous_land_fraction"] = round(ambiguous / land.size, 4)
        if log_fn:
            log_fn("已排除与外海连续的偏色区域，使用实测海面复核码头。")
    return CoastFit(matrix, score, dict(geometry, anchor="south_dock", south_cover=round(coverage, 4)))
