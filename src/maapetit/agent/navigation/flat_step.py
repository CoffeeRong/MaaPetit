"""Calibrate WASD displacement in rectified pixels. A probe is never a stitch constraint."""
from __future__ import annotations

from collections.abc import Sequence
import math

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from .bundle_stitcher import GridObservations, extract_features, rectify_tiles


def horizontal_shift(a: Frame, b: Frame, *, reverse: bool, valid: Frame | None = None) -> float | None:
    """Wide strip search, distinct from the bundle's multi-patch displacement fit."""
    if a.shape != b.shape or a.ndim not in (2, 3) or min(a.shape[:2]) < 96:
        return None
    if reverse:
        a, b = b, a
    if a.ndim == 3:
        a, b = extract_features(a), extract_features(b)
    h, w = a.shape
    # Stay clear of the lower HUD. A high but periodic maximum cannot calibrate a pulse.
    y, end, margin = round(.137*h), round(.768*h), max(3, round(.032*h))
    x = round(.03*w)
    template = b[y:end, x:x+round(.157*w)]
    if template.std() < 3.:
        return None
    surface = cv2.matchTemplate(a[y-margin:end+margin, x:w-8], template, cv2.TM_CCOEFF_NORMED)
    _, peak, _, (dx, dy) = cv2.minMaxLoc(surface)
    if not (peak >= .60 and abs(dy-margin) <= max(3, .01*h) and .05*w <= dx <= .75*w):
        return None
    if valid is not None:
        height, width = template.shape
        if valid.shape != (h, w) or not all(
            np.all(valid[ty:ty+height, tx:tx+width]) for ty, tx in ((y, x), (y-margin+dy, x+dx))
        ):
            return None
    surface[:, max(0, dx-7):dx+8] = -1
    return float(dx) if peak - float(surface.max()) >= .10 else None


def calibrated_pulses(
    shifts: Sequence[float | None], size: tuple[int, int], pulses: tuple[float, float],
) -> tuple[float, float] | None:
    """Shorten only when *both* observed steps fall inside the corrected window."""
    width, height = size
    hx, hy = pulses
    if len(shifts) != 2 or not all(math.isfinite(t) and t > .04 for t in pulses):
        return None
    a, b = shifts
    if a is None or b is None or not all(math.isfinite(t) for t in (a, b, width, height)):
        return None
    if not (width > 0 and height > 0 and .42*width < min(a, b) <= max(a, b) <= .75*width):
        return None
    rate = max(a, b) / hx
    dx = max(.04, .34*width/rate)
    dy = max(.04, .45*height/rate)
    # The last step may be clipped by the east stop. Bound the slower
    # step as well, so shortening cannot collapse the baseline.
    dx, dy = round(dx, 3), round(min(hy, dy), 3)
    if (dx >= hx or min(a, b)*dx/hx <= .18*width or rate*dx >= .42*width
            or dy > hy or rate*dy >= .57*height):
        return None
    return dx, dy


def probe_steps(
    tiles: Sequence[Frame], mask: Frame | None, pulses: tuple[float, float], *, observations: GridObservations | None = None,
) -> tuple[float, float] | None:
    if len(tiles) != 3 or any(t.shape != tiles[0].shape for t in tiles) or min(tiles[0].shape[:2]) < 96:
        return None
    if mask is not None:
        images, _, valid = rectify_tiles(tiles, tile_valid_mask=mask, observations=observations)
    else:
        images, _ = rectify_tiles(tiles, observations=observations)
        valid = None
    h, w = images[0].shape[:2]
    if min(w, h) < 96:
        return None
    features = [extract_features(im) for im in images]
    shifts = [horizontal_shift(a, b, reverse=False, valid=valid) for a, b in zip(features, features[1:])]
    return calibrated_pulses(shifts, (w, h), pulses)


def vertical_correction(before: Frame, after: Frame, mask: Frame | None, pulse: float) -> float | None:
    """Independently bound the first northward step with two disjoint unobstructed strips."""
    if (not math.isfinite(pulse) or pulse <= .04 or before.shape != after.shape or before.ndim != 3 or before.shape[2] != 3
            or min(before.shape[:2]) < 96 or (mask is not None and mask.shape != before.shape[:2])):
        return None
    h, w = before.shape[:2]
    # A fixed pair can land on the same repeated landmark or miss contrary
    # motion on the other side. Split clear columns into non-overlapping
    # search regions, including the horizontal tolerance in each region.
    y, end, margin = round(.03*h), round(.15*h), max(3, round(.008*w))
    clear = np.ones(w, bool) if mask is None else mask[y:].all(axis=0)
    bounds = np.flatnonzero(np.diff(np.pad(clear, 1))).reshape(-1, 2)
    shifts: list[int] = []
    for low, high in bounds:
        width = int(high-low)
        count = width // (math.ceil(.16*w) + 2*margin)
        for i in range(count):
            left = int(low) + width*i//count
            right = int(low) + width*(i+1)//count
            patch = extract_features(before[:end+margin, left:right])[y:end, margin:-margin]
            if patch.std() < 3.:
                continue
            region = extract_features(after[:, left:right])[y:]
            scores = cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED)
            _, best, _, (x, dy) = cv2.minMaxLoc(scores)
            if best < .7:
                continue
            scores[max(0, dy-6):dy+7] = -1
            if best - float(scores.max()) < .1:
                continue
            # Uninformative strips abstain. A distinct peak for a different
            # motion vetoes a retry, even if two other strips agree.
            if not .57*h < dy <= .84*h or abs(x-margin) > margin//2:
                return None
            shifts.append(dy)
    if len(shifts) < 2 or max(shifts)-min(shifts) > max(2, h*.01):
        return None
    shorter = round(.45*h*pulse/max(shifts), 3)
    return shorter if .04 <= shorter < pulse else None
