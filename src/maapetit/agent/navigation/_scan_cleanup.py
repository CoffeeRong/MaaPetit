"""Remove a confirmed player overlay without sampling it into adjacent terrain."""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from .map_player_locator import scan_player_mask


def _repeated_patch(image: Frame, mask: Frame, window: tuple[slice, slice], radius: int) -> Frame | None:
    """Accept repeated paving or farmland only if two distinct repeats agree."""
    patch, hole = image[window], mask[window]
    h, w = hole.shape
    ring = cv2.dilate(hole, np.ones((13, 13), np.uint8)) - hole
    if np.count_nonzero(ring) < 80 or patch[ring > 0].std(axis=0).max() < 15:
        return None
    y, x = window
    area = np.s_[max(0, y.start-radius):y.stop+radius, max(0, x.start-radius):x.stop+radius]
    search = image[area]
    error = cv2.matchTemplate(search, patch, cv2.TM_SQDIFF, mask=ring)
    occupied = cv2.matchTemplate(mask[area], ((hole | ring) > 0).astype(np.uint8), cv2.TM_CCORR)
    error[occupied > 100] = np.inf
    first = None
    for _ in range(5):
        row, col = np.unravel_index(error.argmin(), error.shape)
        if error[row, col] > 22**2 * np.count_nonzero(ring) * 3:
            return None
        candidate = search[row:row+h, col:col+w]
        if first is None:
            first = candidate
        elif cv2.absdiff(candidate, first)[hole > 0].mean() < 12:
            return first
        # Independent repeats can share a border. Do not accept the next
        # pixel of the same correlation peak as a second observation.
        error[max(0, row-h//2):row+h//2+1, max(0, col-w//2):col+w//2+1] = np.inf
    return None


def clean_scan_player(image: Frame, scale: float) -> Frame:
    mask = scan_player_mask(image, scale)
    if not mask.any():
        return image
    radius = max(1, round(2 * scale))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*radius+1, 2*radius+1))
    mask = cv2.dilate(mask, kernel)
    x, y, w, h = cv2.boundingRect(mask)
    if max(w, h) > 140 * scale:
        # Multiple distant names cannot be repaired with one local sample.
        return cv2.inpaint(image, mask, 5., cv2.INPAINT_TELEA)
    window = np.s_[max(0, y-8):y+h+8, max(0, x-8):x+w+8]
    replacement = _repeated_patch(image, mask, window, round(155 * scale))
    if replacement is None:
        replacement = cv2.inpaint(image[window], mask[window], 5., cv2.INPAINT_TELEA)
    result = image.copy()
    cv2.copyTo(replacement, mask[window], result[window])
    return result
