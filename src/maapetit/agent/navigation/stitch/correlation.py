"""Check weak overlaps on the common support, independent of the patch vote."""
from __future__ import annotations

from collections import Counter
import math

import cv2
import numpy as np

from maapetit.agent.img_types import Frame

type Shift = tuple[float, float, float]


def contrast(tile: Frame) -> Frame:
    """Bound the influence of bright grid lines without amplifying flat colour."""
    signal = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY).astype(np.float32)
    blurred = cv2.GaussianBlur(signal, (0, 0), 10.)
    signal -= blurred
    cv2.GaussianBlur(signal, (0, 0), 1.25, dst=signal)
    np.square(signal, out=blurred)
    np.add(blurred, 1., out=blurred)
    np.sqrt(blurred, out=blurred)
    signal /= blurred
    return signal


def _reject(reasons: Counter[str] | None, cause: str) -> None:
    if reasons is not None:
        reasons[cause] += 1


def _peak(
    region: Frame, patch: Frame, floor: float, gap: float, reasons: Counter[str] | None,
) -> tuple[int, int, float] | None:
    if min(patch.shape) < 24:
        return _reject(reasons, "支持区不足")
    if cv2.meanStdDev(patch)[1][0, 0] < .04:
        return _reject(reasons, "缺少纹理")
    scores = cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, y) = cv2.minMaxLoc(scores)
    if best < floor:
        return _reject(reasons, "相关性不足")
    # A long plateau or a second peak one canopy / grid cell away is ambiguous.
    scores[max(0, y-7):y+8, max(0, x-7):x+8] = -1.
    if best - float(scores.max()) < gap:
        return _reject(reasons, "重复峰")
    if x in (0, scores.shape[1]-1) or (len(scores) > 1 and y in (0, len(scores)-1)):
        return _reject(reasons, "峰值落在边界")
    return x, y, best


def horizontal(
    west: Frame, east: Frame, valid: Frame | None, limit: int, *, flat: bool = False,
    reasons: Counter[str] | None = None,
) -> Shift | None:
    """Opposite templates have different support. Neither can inherit a peak."""
    h, w = west.shape
    pad = min(23, round(.04*w))
    top, bottom = round(.11*h), round(.77*h)
    if limit < 4 or w-2*pad-limit < 24 or bottom-top < 24:
        return _reject(reasons, "支持区不足")
    if valid is not None:
        if valid.shape != (h, w):
            return _reject(reasons, "支持区不足")
        # Ignore the fixed tabs, not dark terrain. The same rows must be
        # usable over the *entire* search range in both directions.
        clear = valid[top:bottom, pad:w-pad].all(axis=1)
        if not clear.all():
            runs = np.flatnonzero(np.diff(np.pad(clear, 1))).reshape(-1, 2)
            if not len(runs):
                return _reject(reasons, "支持区不足")
            a, b = max(runs, key=lambda p: p[1]-p[0])
            if b-a < .35*h:
                return _reject(reasons, "支持区不足")
            top, bottom = top+int(a), top+int(b)
    left = west[top:bottom, pad:w-pad]
    right = east[top:bottom, pad:w-pad]
    floor, gap = (.45, .12) if flat else (.65, .06)
    forward = _peak(left, right[:, :-limit], floor, gap, reasons)
    if not forward:
        return None
    backward = _peak(right, left[:, limit:], floor, gap, reasons)
    if not backward:
        return None
    if abs(forward[0]+backward[0]-limit) > (3 if flat else 1.5):
        return _reject(reasons, "双向位移冲突")
    dx = .5 * (forward[0] + limit-backward[0])
    if dx <= 5:
        return _reject(reasons, "位移不足")
    return dx, 0., min(forward[2], backward[2])


def clipped_shift(first: Frame, second: Frame, valid: Frame | None, direction: int) -> Shift | None:
    """Confirm a truncated horizontal peak on opposite templates and separated strips."""
    west, east = (first, second) if direction > 0 else (second, first)
    h, w = west.shape
    found = horizontal(west, east, valid, w // 2, flat=True)
    if found is None or found[0] <= int(.42 * w):
        return None
    # Opposite templates can still get all their texture from a single
    # moving object. Test both halves at the proposed shift, without a
    # second wide search or another pyramid.
    dx = round(found[0])
    pad = min(23, round(.04*w))
    end = w - pad - dx
    score = found[2]
    for top, bottom in ((.11, .39), (.49, .77)):
        y, stop = round(top*h), round(bottom*h)
        if valid is not None and not valid[y:stop, pad:w-pad].all():
            return None
        a = west[y:stop, pad+dx:w-pad]
        z = east[y:stop, pad:end]
        if min(cv2.meanStdDev(band)[1][0, 0] for band in (a, z)) < .04:
            return None
        support = cv2.matchTemplate(a, z, cv2.TM_CCOEFF_NORMED)[0, 0]
        if not support >= .45:
            return None
    return direction * found[0], 0., score


def vertical(
    north: Frame, south: Frame, valid: Frame | None, side: int, limit: int,
    *, reasons: Counter[str] | None = None,
) -> Shift | None:
    """Wide two-dimensional search, rejecting ties on either axis."""
    h, w = north.shape
    pad = 10
    if limit < 8 or side < 2 or h-limit-2*pad < 24 or w-2*(side+pad) < 24:
        return _reject(reasons, "支持区不足")
    if valid is not None:
        if valid.shape != (h, w):
            return _reject(reasons, "支持区不足")
        # Rectification can remove different slivers of the two ends.
        band = valid[pad:h-pad]
        xs = np.flatnonzero(band.all(axis=0))
        if not len(xs):
            return _reject(reasons, "支持区不足")
        pad_x = max(pad, int(xs[0]), w-1-int(xs[-1]))
        if not band[:, pad_x:w-pad_x].all() or w-2*(side+pad_x) < w*.4:
            return _reject(reasons, "支持区不足")
    else:
        pad_x = pad
    left, right = pad_x, w-pad_x
    a = north[pad+6:h-pad, left:right]
    b = south[pad:h-pad-limit, left+side:right-side]
    first = _peak(a, b, .65, .06, reasons)
    if first is None:
        return None
    a = south[pad:h-pad-6, left:right]
    b = north[pad+limit:h-pad, left+side:right-side]
    second = _peak(a, b, .65, .06, reasons)
    if second is None:
        return None
    dx, dy = first[0]-side, first[1]+6
    rx, ry = side-second[0], limit-second[1]
    if math.hypot(dx-rx, dy-ry) > 1.5:
        return _reject(reasons, "双向位移冲突")
    return (dx+rx)*.5, (dy+ry)*.5, min(first[2], second[2])


def sweep_shift(west: Frame, east: Frame, valid: Frame | None) -> float | None:
    """Two separated latitudes must agree, both ways, before shortening a key pulse."""
    h, w = west.shape
    votes: list[tuple[int, float]] = []
    for k in range(4):
        y, stop = round((.04+.19*k)*h), round((.28+.19*k)*h)
        mask = valid[y:stop] if valid is not None else None
        shift = horizontal(west[y:stop], east[y:stop], mask, round(.65*w), flat=True)
        if shift and shift[2] >= .55:
            votes.append((k, shift[0]))
    if not votes or votes[-1][0]-votes[0][0] < 2:
        return None
    steps = [s for _, s in votes]
    if min(steps) < .05*w or max(steps)-min(steps) > max(3, .01*w):
        return None
    return float(np.median(steps))
