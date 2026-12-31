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


def _band_shift(before: Frame, after: Frame, valid: Frame | None) -> float | None:
    """A bad left strip can be all water. Seek the same motion in separate latitude bands."""
    a, b = cv2.pyrDown(before), cv2.pyrDown(after)
    h, w = a.shape
    # Start beyond the rejected strip, otherwise its static pixels also
    # suppress the independent peak on frames with a blank western margin.
    x = round(.187*w)
    end = 2*x
    margin = max(3, round(.03*h))
    shifts: list[int] = []
    for top in (.08, .32, .56):
        y, bottom = round(top*h), round((top+.22)*h)
        patch = b[y:bottom, x:end]
        if patch.std() < 2.:
            continue
        scores = cv2.matchTemplate(a[y-margin:bottom+margin, x:w-4], patch, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (dx, loc) = cv2.minMaxLoc(scores)
        dy = loc-margin
        if peak < .65 or dx >= scores.shape[1]-1:
            continue
        scores[:, max(0, dx-4):dx+5] = -1
        if peak - float(scores.max()) < .10:
            continue
        if valid is not None and any(
            not valid[2*(y+j):2*(bottom+j), 2*(x+i):2*(end+i)].all() for i, j in ((0, 0), (dx, dy))
        ):
            continue
        if dx < .05*w or abs(dy) > max(2, .01*h):
            return None
        # A single grid line can also peak in a large blank strip. Check the
        # opposite search independently, with the same unclipped texture.
        target = a[y+dy:bottom+dy, x+dx:end+dx]
        back = cv2.matchTemplate(b[y-margin:bottom+margin], target, cv2.TM_CCOEFF_NORMED)
        _, _, _, (rx, ry) = cv2.minMaxLoc(back)
        if abs(rx-x) > 2 or abs(ry-margin) > 2:
            continue
        shifts.append(dx)
    if len(shifts) < 2 or max(shifts)-min(shifts) > max(2, w*.01):
        return None
    return 2. * float(np.median(shifts))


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
    """Return the verified unchanged pulses, a shorter trial or None for an unknown stride."""
    if (len(tiles) != 3 or any(t.shape != tiles[0].shape for t in tiles) or min(tiles[0].shape[:2]) < 96
            or (mask is not None and mask.shape != tiles[0].shape[:2])):
        return None
    if mask is not None:
        images, _, valid = rectify_tiles(tiles, tile_valid_mask=mask, observations=observations)
    else:
        images, _ = rectify_tiles(tiles, observations=observations)
        valid = None
    h, w = images[0].shape[:2]
    if min(w, h) < 96:
        return None
    previous = extract_features(images[0])
    shifts: list[float] = []
    for image in images[1:]:
        current = extract_features(image)
        shift = horizontal_shift(previous, current, reverse=False, valid=valid)
        if shift is None:
            shift = _band_shift(previous, current, valid)
        if shift is None:
            return None
        shifts.append(shift)
        previous = current
    if max(shifts) <= .42*w:
        return pulses
    return calibrated_pulses(shifts, (w, h), pulses)


def _vertical_peak(source: Frame, region: Frame, y: int, end: int, margin: int) -> tuple[int, int] | None:
    patch = source[y:end, margin:-margin]
    if patch.std() < 3.:
        return None
    scores = cv2.matchTemplate(region[y:], patch, cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, dy) = cv2.minMaxLoc(scores)
    if best < .7:
        return None
    scores[max(0, dy-6):dy+7] = -1
    if best - float(scores.max()) >= .1:
        return x, dy

    # Vertical grid lines can dominate every candidate equally. A unique
    # peak in the directional derivative may confirm the same displacement.
    # Never use that derivative to choose a different repeat of the grid.
    detail = cv2.Sobel(source, cv2.CV_32F, 0, 1)[y:end, margin:-margin]
    if detail.std() < 1.5:
        return None
    gradient = cv2.Sobel(region, cv2.CV_32F, 0, 1)
    scores = cv2.matchTemplate(gradient[y:], detail, cv2.TM_CCOEFF_NORMED)
    _, peak, _, (rx, ry) = cv2.minMaxLoc(scores)
    if peak < .80 or max(abs(rx-x), abs(ry-dy)) > 2:
        return None
    scores[max(0, ry-6):ry+7] = -1
    return (x, dy) if peak - float(scores.max()) >= .15 else None


def probe_vertical(before: Frame, after: Frame, mask: Frame | None, pulse: float) -> float | None:
    """Use the same three outcomes as probe_steps, independently of horizontal speed."""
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
            peak = _vertical_peak(
                extract_features(before[:end+margin, left:right]), extract_features(after[:, left:right]),
                y, end, margin,
            )
            if peak is None:
                continue
            x, dy = peak
            # Uninformative strips abstain. A distinct peak for a different
            # motion vetoes a retry, even if two other strips agree.
            if not .05*h <= dy <= .84*h or abs(x-margin) > margin//2:
                return None
            shifts.append(dy)
    if len(shifts) < 2 or max(shifts)-min(shifts) > max(2, h*.01):
        return None
    if max(shifts) <= .57*h:
        return pulse
    if min(shifts) <= .57*h:
        return None
    shorter = round(.45*h*pulse/max(shifts), 3)
    return shorter if .04 <= shorter < pulse else None


def vertical_correction(before: Frame, after: Frame, mask: Frame | None, pulse: float) -> float | None:
    """Only an independently confirmed overstep can veto the retried turn early."""
    measured = probe_vertical(before, after, mask, pulse)
    return measured if measured != pulse else None
