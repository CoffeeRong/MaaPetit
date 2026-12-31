"""Crown geometry in tilted M-map scans, independent of pathfinding cell size."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
import math
from typing import Literal

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool

from ._orchard import Box, orchard_boxes, shaded_tips, touching_rows


@dataclass(frozen=True, slots=True)
class Crown:
    box: Box
    species: Literal["plain", "fruit"]
    confidence: float
    touching: bool = False

    def same_face(self, box: Box) -> bool:
        x, y, w, h = self.box
        a, b, u, v = box
        return abs(x+w/2-a-u/2) < .7*min(w, u) and abs(y+h/2-b-v/2) < .8*min(h, v)

    def overlaps(self, box: Box) -> bool:
        """Consolidate fragments, not two adjacent crowns or an enclosing building."""
        x, y, w, h = self.box
        bx, by, bw, bh = box
        if bw > 1.65 * w or bh > 1.65 * h:
            return False
        dx = min(x + w, bx + bw) - max(x, bx)
        dy = min(y + h, by + bh) - max(y, by)
        return dx > 0 and dy > 0 and dx * dy > 0.45 * min(w * h, bw * bh)


def _split_row(mask: MaskBool, width: float) -> list[tuple[int, int]]:
    """A vertical light/dark gradient is common within one crown. Split only
    across a horizontal gap separating substantial, independently round lobes.
    """
    h, w = mask.shape
    if w <= max(1.5 * width, 1.65 * h):
        return [(0, w)]
    distance = cv2.distanceTransform(np.pad(mask.astype(np.uint8), 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
    peaks = distance.max(axis=0)
    centers: list[int] = []
    for i in np.argsort(-peaks):
        if peaks[i] < 0.21 * width:
            break
        if all(abs(i - c) > 0.88 * width for c in centers):
            centers.append(int(i))
    centers.sort()
    cuts = [0]
    for left, right in zip(centers, centers[1:]):
        valley = left + int(np.argmin(peaks[left:right]))
        if peaks[valley] <= 0.65 * min(peaks[left], peaks[right]):
            cuts.append(valley)
    cuts.append(w)
    return list(zip(cuts, cuts[1:]))


def _components(mask: MaskBool, scale: float, *, groups: bool = False) -> Iterator[tuple[Box, MaskBool]]:
    side = max(3, round(2 * scale) * 2 + 1)
    clean = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((side, side), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(clean)
    for idx in range(1, count):
        x, y, w, h, area = map(int, stats[idx])
        if min(w, h) < 12 * scale or area <= 145 * scale**2:
            continue
        if (w <= 160 * scale and h <= 66 * scale) or (groups and w*h <= 120000 * scale**2 and area >= .4*w*h):
            yield (x, y, w, h), labels[y:y + h, x:x + w] == idx


def _shaded(pixels: Frame, mask: MaskBool) -> bool:
    """Sky-lit tips fade into shadow at the trunk, even with a blue colour cast."""
    rows = np.nonzero(mask)[0]
    top = pixels[rows < mask.shape[0] * 0.45, 2]
    bottom = pixels[rows >= mask.shape[0] * 0.55, 2]
    return bool(len(top) and len(bottom) and np.median(top) - np.median(bottom) >= 15)


def _pine_profile(hsv: Frame, green: list[tuple[Box, MaskBool]], scale: float) -> tuple[float, float] | None:
    """Learn mature crown width and the lower pine hue from the same shaded population."""
    widths, hues = [], []
    for (x, y, w, h), mask in green:
        if not (20 * scale <= w <= 42 * scale and 0.57 <= w / h <= 1.16 and mask.mean() >= 0.60):
            continue
        pixels = hsv[y:y + h, x:x + w][mask]
        hue, sat, value = np.median(pixels, axis=0)
        if 40 <= hue <= 82 and sat >= 105 and value > 96 and _shaded(pixels, mask):
            widths.append(w)
            hues.append(float(hue))
    if len(widths) < 4:
        return None
    median = float(np.median(widths))
    if np.median(np.abs(np.asarray(widths) - median)) > 0.2 * median:
        return None
    # Yellow-green square crowns also shift in cool light, but less than pines.
    return median, max(38.0, min(45.0, float(np.median(hues)) - 12.0))


def detect_scan_crowns(image: Frame, valid: MaskBool, scale: float, *, planar: bool) -> tuple[list[Crown], float]:
    """Keep native evidence and recover clipped colours on warm, snowy scans.

    Multiplying a clipped blue channel cannot restore hue. Estimate an
    additive cast from bright ground only when the canopy blues clip too.
    Keep this second pass out of geometric relief correction.
    """
    crowns, width = scan_crowns(image, valid, scale, planar=planar, groups=planar)
    if not width or not planar or not crowns:
        return crowns, width
    blue, green, red = (image[:, :, i] for i in range(3))
    clipped = valid & (blue <= 8) & (green > 115) & (red <= green)
    if np.count_nonzero(clipped) < width * width * 2:
        return crowns, width
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    high = cv2.max(cv2.max(blue, green), red)
    low = cv2.min(cv2.min(blue, green), red)
    bright = valid & (gray > 220) & (high - low <= 115)
    if np.count_nonzero(bright) < max(512, valid.sum() * .05):
        return crowns, width
    neutral = np.median(image[bright], axis=0)
    if neutral[1] - neutral[0] < 48 or neutral[2] < neutral[1]:
        return crowns, width
    cast = np.floor(neutral.mean() - neutral)
    balanced = cv2.add(image, cast)
    extra, adjusted = scan_crowns(balanced, valid, scale, planar=True)
    if not .75 * width <= adjusted <= 1.25 * width:
        return crowns, width
    for candidate in extra:
        if not any(c.overlaps(candidate.box) or candidate.overlaps(c.box) for c in crowns):
            crowns.append(candidate)
    return crowns, width


def _blossoms(
    hsv: Frame, valid: MaskBool, scale: float, *, planar: bool, require_core: bool,
) -> Iterator[tuple[Box, MaskBool]]:
    hue, sat, val = hsv.transpose(2, 0, 1)
    lit = valid & (sat <= 168) & (val >= 149)
    if not require_core:
        yield from _components(lit & (hue >= 3) & (hue <= 21) & (sat >= 50), scale)
    if not planar:
        return
    # Highlights can wash out the petals. Admit the paler silhouette only
    # around a saturated red center, including reds across the hue wrap.
    pale = lit & ((hue <= 18) | (hue >= 163)) & (sat >= 26)
    for box, mask in _components(pale, scale):
        x, y, w, h = box
        middle = np.zeros_like(mask)
        middle[h//5:h-h//5, w//5:w-w//5] = True
        colors = hsv[y:y+h, x:x+w]
        core = colors[mask & middle]
        rim = colors[mask & ~middle]
        # Correcting the sunset cast can turn a cliff red too. Its
        # saturation is similar across the entire face, unlike a blossom.
        if not core.size or not rim.size or np.median(core[:, 1]) - np.median(rim[:, 1]) < 15:
            continue
        red = ((core[:, 0] <= 5) | (core[:, 0] >= 163)) & (core[:, 1] >= 55)
        petals = (rim[:, 0] > 5) & (rim[:, 0] <= 18)
        if red.mean() >= .10 and petals.mean() >= .60:
            yield box, mask


def _lawn_hue(hue: Frame, leaves: MaskBool, valid: MaskBool, *, upper: int = 66) -> float | None:
    # A broad, uniform lawn joins unrelated crowns. Snow, sea and scattered
    # foliage must not calibrate the background, even in warm light.
    sample = hue[::4, ::4]
    grass = sample[leaves[::4, ::4] & (sample >= 38) & (sample <= upper)]
    if len(grass) < max(256, .16 * np.count_nonzero(valid[::4, ::4])):
        return None
    center = float(np.median(grass))
    return center if np.median(np.abs(grass - center)) <= 3 else None


def _gold(hsv: Frame, valid: MaskBool, scale: float, *, planar: bool, width: float) -> Iterator[tuple[Box, MaskBool]]:
    # Close the shadow between lobes. The median still has to be bright.
    hue, sat, val = hsv.transpose(2, 0, 1)
    mask = valid & (hue >= 23) & (hue <= 30) & (sat >= 194) & (val >= (180 if planar else 206))
    if planar:
        diameter = 2 * max(1, round(.1 * width)) + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
        mask = valid & (cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, kernel) > 0)
    yield from _components(mask, scale)


def scan_crowns(
    image: Frame, valid: MaskBool, scale: float, *, planar: bool = False, supplement: bool = False,
    groups: bool = False, observed: MaskBool | None = None,
) -> tuple[list[Crown], float]:
    """Learn optical scale from mature crowns. On a grid the general detector
    already covers square crowns. Only supplement it with independent shading
    or a flower center, never a uniform patch of paving, sand or rooftop.
    """
    if not math.isfinite(scale) or scale <= 0:
        return [], 0
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    leaves = valid & (hue >= 30) & (hue <= 86) & (sat >= 93) & (val >= 60)
    lawn = _lawn_hue(hue, leaves, valid) if planar else None
    if planar:
        if lawn is not None:
            leaves &= (hue >= lawn + 7) | (hue <= lawn - 10)
        # A narrow strip of cliff or fence can join a crown to the bank.
        diameter = 2 * max(1, round(5 * scale)) + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
        leaves = cv2.morphologyEx(leaves.astype(np.uint8), cv2.MORPH_OPEN, kernel) > 0
    green = list(_components(leaves, scale, groups=groups))
    profile = _pine_profile(hsv, green, scale)
    crowns: list[Crown] = []
    rows: list[Crown] = []
    if groups:
        for box, kind in touching_rows(image, hsv, valid if observed is None else observed, scale):
            if not any(c.same_face(box) for c in rows):
                rows.append(Crown(box, "plain" if kind == "plain" else "fruit", .78, touching=True))
    if profile is None:
        if not groups:
            return [], 0
        # Reserve the wider cool-light range for a failed calibration. A
        # bimodal lawn must not merge two already distinct foreground hues.
        if lawn is None:
            lawn = _lawn_hue(hue, leaves, valid, upper=75)
            if lawn is not None:
                leaves &= (hue >= lawn + 7) | (hue <= lawn - 10)
                green = list(_components(leaves, scale, groups=True))
        if lawn is not None:
            crowns = [Crown(box, "plain", .80) for box in shaded_tips(hsv, valid, scale)]
        if crowns:
            # On grass, shaded bases can join adjacent green crowns to the
            # background. Separate bright faces before measuring their stems.
            faces = cv2.inRange(hsv, np.array([30, 99, 120], np.uint8), np.array([45, 212, 255], np.uint8)) > 0
            green.extend(_components(faces & valid, scale))
        for box in orchard_boxes(hsv, valid, green, scale):
            if not any(c.overlaps(box) for c in crowns):
                crowns.append(Crown(box, "fruit", .78))
        if not any(c.species == "plain" for c in crowns):
            return _include_rows(crowns, rows), 0
        # These normalized silhouettes constrain blossom size locally.
        # They must never set global optical scale or affect relief correction.
        width, pine_hue = float(crowns[0].box[2]), 0.
        green = []
    else:
        width, pine_hue = profile
        if groups:
            green = [(box, m) for box, m in green if box[2] <= 160 * scale and box[3] <= 66 * scale]
    # Bright square crowns and warm blossom crowns can appear with a much
    # smaller width than a conifer. The latter sit next to similarly warm sand.
    pink = _blossoms(hsv, valid, scale, planar=planar, require_core=supplement or profile is None)
    gold = () if supplement else _gold(hsv, valid, scale, planar=planar, width=width)
    for group, parts in (("leaf", green), ("blossom", pink), ("gold", gold)):
        for (x, y, _, h), mask in parts:
            # On a seam the same conifer can have two overlapping tips.
            # A full, narrow silhouette still belongs to a single trunk.
            max_height = 2.05 if group == "leaf" and mask.mean() > 0.76 else 1.83
            min_height = (0.55 if group == "blossom" else 0.66) * width
            if lawn is not None and group == "leaf":
                # Keep a square fruit crown whose sampled height rounded down.
                min_height = round(min_height)
            if not min_height <= h <= max_height * width:
                continue
            sections = _split_row(mask, width)
            max_width = 1.48 if len(sections) > 1 else 1.32
            for a, b in sections:
                w = b - a
                min_width = 0.45 if group == "blossom" else 0.55
                if not (min_width * width <= w <= max_width * width and 0.48 <= w / h <= 1.40):
                    continue
                filled = mask[:, a:b]
                if filled.mean() < (0.50 if group == "gold" or len(sections) > 1 else 0.56):
                    continue
                pixels = hsv[y:y+h, x+a:x+b][filled]
                color, saturation, light = np.median(pixels, axis=0)
                if group == "leaf":
                    if not (32 <= color <= 82 and saturation >= 105 and light >= 96):
                        continue
                    if color >= pine_hue:
                        if not _shaded(pixels, filled):
                            continue
                    elif supplement or light < 148 or saturation > 197:
                        continue
                elif group == "blossom":
                    if saturation > 132 or light < 182 or w > width or h < round(.82 * w):
                        continue
                    # Require a reddish core. Sunlit offshore posts and
                    # scallops in the beach contour are uniformly ochre.
                    if np.mean(pixels[:, 0] <= 17) < 0.1:
                        continue
                elif light < 221:
                    continue
                plain = group == "leaf" and color >= pine_hue
                score = min(0.96, 0.55 + float(filled.mean()) * 0.45)
                candidate = Crown((x + a, y, w, h), "plain" if plain else "fruit", score)
                if not any(c.overlaps(candidate.box) for c in crowns):
                    crowns.append(candidate)
    return _include_rows(crowns, rows), width if profile else 0.


def _include_rows(crowns: list[Crown], rows: list[Crown]) -> list[Crown]:
    # A touching row cannot calibrate the width of unrelated buildings.
    if not rows:
        return crowns
    for row in rows:
        for i, c in enumerate(crowns):
            if c.same_face(row.box) or c.overlaps(row.box) or row.overlaps(c.box):
                crowns[i] = replace(c, touching=True)
                break
        else:
            crowns.append(row)
    return crowns
