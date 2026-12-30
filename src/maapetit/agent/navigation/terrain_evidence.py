"""Require distributed inland evidence before trusting any cached elevation.

Island coastlines and even sections of the interior can be shared. Test the
predicted cliff faces against equally wide parallel strips on either side.
Work on the existing registration at three samples per cell, never on a new
full-resolution copy. No island names, account numbers or absolute landmarks.
"""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame


def terrain_evidence(image: Frame, terrain: Frame, cell: int) -> dict[str, float | bool]:
    """Check the registered image without shifting it to maximise the score."""
    result: dict[str, float | bool] = {"confirmed": False}
    if (terrain.ndim != 2 or image.ndim != 3 or image.shape[2] != 3 or cell <= 0
            or image.shape[:2] != (terrain.shape[0]*cell, terrain.shape[1]*cell)
            or min(terrain.shape) < 32 or max(terrain.shape) > 512):
        return result
    height, width = terrain.shape
    reduced = cv2.resize(image, (width*3, height*3), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(reduced, cv2.COLOR_BGR2GRAY)
    # Exclude unknown boundaries, off-map black strips and ocean-facing lips.
    observed = np.isfinite(terrain) & (gray[1::3, 1::3] > 6)
    # Five cells cover the furthest control (10 samples plus up to 5
    # samples from the start of the current row), including the last row.
    interior = cv2.erode(observed.astype(np.uint8), np.ones((11, 11), np.uint8),
                         borderType=cv2.BORDER_CONSTANT, borderValue=(0,))
    votes = []
    for axis in (0, 1):
        first, second = ((terrain[:-1], terrain[1:]) if axis == 0 else (terrain[:, :-1], terrain[:, 1:]))
        # Always compare the observed directional gradient with controls in
        # the same direction. Shadows can fall just below the cliff lip.
        rise = np.zeros(first.shape, dtype=np.float32)
        np.subtract(second, first, where=np.isfinite(first) & np.isfinite(second), out=rise)
        np.abs(rise, out=rise)
        rows, cols = np.nonzero((rise > .4) & (np.maximum(first, second) > .35)
                                & interior[:rise.shape[0], :rise.shape[1]].astype(bool))
        if len(rows) < 16:
            return result
        edges = np.abs(cv2.Sobel(gray, cv2.CV_16S, axis, 1-axis, ksize=3))
        kernel = np.ones((6, 2) if axis == 0 else (2, 5), np.uint8)
        strength = cv2.dilate(edges, kernel)
        np.minimum(strength, 160, out=strength)
        y = (rows+1)*3 + 2*(1-axis)
        x = (cols+1)*3 - 2*(1-axis)
        dy, dx = 10*(1-axis), 10*axis
        center = strength[y, x]
        control = .5*(strength[y-dy, x-dx] + strength[y+dy, x+dx])
        contrast = center - control
        support = (center > 32) & (contrast > 15)
        contrary = (control > 32) & (contrast < -15)
        votes.append((rows, cols, contrast, support, contrary))

    rows, cols, contrast, support, contrary = (np.concatenate(p) for p in zip(*votes, strict=True))
    # Flat or occluded samples are neutral. Demand broad support and at
    # least two positive votes for each clearly better off-edge match.
    # No populated region may independently favour the wrong transform.
    regions = (rows >= height/2).astype(int)*2 + (cols >= width/2)
    counts = np.bincount(regions, minlength=4)
    matches = np.bincount(regions, weights=support, minlength=4)
    conflicts = np.bincount(regions, weights=contrary, minlength=4)
    spread = int(np.count_nonzero((counts >= 12) & (matches >= counts*.4)))
    veto = bool(np.any((counts >= 12) & (conflicts > matches)))
    share, against, gain = float(np.mean(support)), float(np.mean(contrary)), float(np.mean(contrast))
    result.update(samples=len(rows), regions=spread, support=round(share, 4), conflict=round(against, 4),
                  contrast=round(gain, 2), regional_conflict=veto,
                  confirmed=not veto and spread >= 3 and share >= .4 and share >= 2*against and gain >= 15.)
    return result
