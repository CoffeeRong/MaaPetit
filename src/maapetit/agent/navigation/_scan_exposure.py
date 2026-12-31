"""Estimate residual exposure and white balance on verified overlaps of a maximum-zoom sweep."""
from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

from maapetit.agent.img_types import Frame


def _relative_light(
    first: Frame, second: Frame, dx: int, dy: int, valid: Frame | None, shading: Frame | None,
) -> Frame | None:
    """Compare the same flat surfaces near the overlap bisector, away from strong vignetting."""
    h, w = first.shape[:2]
    if abs(dx) + 6 >= w or abs(dy) + 6 >= h:
        return None
    step = max(2, min(h, w) // 54)
    y, x = np.mgrid[max(3, dy+3):min(h-3, h+dy-3):step, max(3, dx+3):min(w-3, w+dx-3):step]
    if not x.size:
        return None
    inside = np.abs(2*x - dx - w) < .36*w
    if valid is not None:
        inside &= (valid[y, x] > 0) & (valid[y-dy, x-dx] > 0)
    y, x = y[inside], x[inside]
    if len(y) < 32:
        return None
    a, b = first[y, x].astype(np.float32), second[y-dy, x-dx].astype(np.float32)
    stable = (np.minimum(a, b).min(axis=1) >= 12) & (np.maximum(a, b).max(axis=1) <= 250)
    for tile, sample, u, v in ((first, a, 0, 0), (second, b, -dy, -dx)):
        for i, j in ((2, 0), (-2, 0), (0, 2), (0, -2)):
            stable &= np.abs(tile[y+u+i, x+v+j] - sample).max(axis=1) < 9
    if np.count_nonzero(stable) < 32:
        return None
    if shading is not None:
        # Compare before integer rounding and apply the same highlight roll-off as the compositor.
        for pixels, gain in ((a, shading[y, x]), (b, shading[y-dy, x-dx])):
            pixels *= protected_gain(pixels, gain)[:, None]
    delta = np.log(b[stable] / a[stable])
    center = np.median(delta, axis=0)
    residual = np.max(np.abs(delta - center), axis=1)
    if np.median(residual) > .065 or np.abs(center).max() > .25:
        return None
    return center


def channel_peak(image: Frame) -> Frame:
    """Peak channel for either a BGR strip or a sampled set of pixels."""
    return np.maximum(np.maximum(image[..., 0], image[..., 1]), image[..., 2])


def protected_gain(image: Frame, gain: Frame) -> Frame:
    """Roll off bright snow uniformly across channels to preserve hue."""
    peak = channel_peak(image).astype(np.float32) / 255.
    return gain / (1. + np.maximum(gain - 1., 0.) * peak**2)


def tile_balance(
    tiles: Sequence[Frame], origins: Sequence[tuple[int, int]], pairs: Sequence[tuple[int, int]],
    valid: Frame | None, shading: Frame | None,
) -> Frame:
    """Fit bounded log gains together, without accumulating drift down a serpentine scan."""
    count = len(tiles)
    normal = np.eye(count) * .25
    rhs = np.zeros((count, 3))
    if valid is not None:
        valid = cv2.erode(valid.astype(np.uint8), np.ones((5, 5), np.uint8))
    for i, j in pairs:
        dx, dy = origins[j][0] - origins[i][0], origins[j][1] - origins[i][1]
        difference = _relative_light(tiles[i], tiles[j], dx, dy, valid, shading)
        if difference is None:
            continue
        normal[i, i] += 1
        normal[j, j] += 1
        normal[i, j] -= 1
        normal[j, i] -= 1
        rhs[i] += difference
        rhs[j] -= difference
    factors = np.linalg.solve(normal, rhs)
    exposure = factors.mean(axis=1, keepdims=True)
    correction = np.clip(exposure, -.09, .09) + np.clip(factors - exposure, -.05, .05)
    return np.exp(correction).astype(np.float32)
