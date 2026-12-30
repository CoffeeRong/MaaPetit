"""Check a fitted camera plane against an independent, region-load grid scan."""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool


def _texture(bgr: Frame) -> Frame:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.GaussianBlur(gray, (3, 3), .6) - cv2.GaussianBlur(gray, (13, 13), 2.5)


def _offset(hd: Frame, grid: Frame, x: int, y: int) -> tuple[int, int] | None:
    # One non-overlapping 12-cell patch per 16-cell chunk. Keep the grid
    # lines outside the patch and search six cells either way at 3 px/cell.
    r = 18
    patch = hd[y-r:y+r, x-r:x+r]
    if patch.std() < 3.:
        return None
    roi = grid[y-2*r:y+2*r, x-2*r:x+2*r]
    scores = cv2.matchTemplate(roi, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (u, v) = cv2.minMaxLoc(scores)
    scores[max(0, v-3):v+4, max(0, u-3):u+4] = 0
    if score < .55 or score - scores.max() < .08:
        return None
    return u-r, v-r


def check_grid(
    plane: Frame, previous: Frame, interior: MaskBool,
) -> tuple[dict[str, float | str], bool]:
    """Only spatially distributed, unambiguous disagreement may veto publication.

    Neither a lack of evidence nor a good match can authorize a scan. The
    shoreline and dock must already have passed their own geometry checks.
    """
    h, w = interior.shape
    size = w * 3, h * 3
    hd = _texture(cv2.resize(plane, size))
    grid = _texture(cv2.resize(previous, size))
    matches = []
    for y in range(24, h-11, 16):
        for x in range(24, w-11, 16):
            if np.mean(interior[y-6:y+6, x-6:x+6]) < .85:
                continue
            offset = _offset(hd, grid, x*3, y*3)
            if offset is not None:
                matches.append((x, y, *offset))
    info: dict[str, float | str] = {"grid_samples": len(matches)}
    if not matches:
        return info, False
    pairs = np.asarray(matches)
    delta = pairs[:, 2:] / 3.
    median = np.median(delta, axis=0)
    distance = np.linalg.norm(delta, axis=1)
    aligned = np.linalg.norm(delta - median, axis=1) <= 1.5
    votes = pairs[aligned, :2]
    info.update(grid_dx=round(float(median[0]), 3), grid_dy=round(float(median[1]), 3),
                grid_error=round(float(np.median(distance)), 3), grid_votes=len(votes))
    coherent = len(votes) >= max(6, .6 * len(pairs)) and np.min(np.ptp(votes, axis=0)) >= 32
    info["grid_supported"] = bool(coherent and np.median(distance) <= 1.)
    return info, bool(coherent and np.linalg.norm(median) >= 2.)
