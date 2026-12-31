"""Require distributed inland evidence before trusting any cached elevation.

Island coastlines and even sections of the interior can be shared. Test the
predicted cliff faces against equally wide parallel strips on either side.
Work on the existing registration at three samples per cell, never on a new
full-resolution copy. No island names, account numbers or absolute landmarks.
"""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool


def _faces(terrain: Frame, axis: int, interior: MaskBool) -> tuple[Frame, Frame]:
    first, second = ((terrain[:-1], terrain[1:]) if axis == 0 else (terrain[:, :-1], terrain[:, 1:]))
    rise = np.zeros(first.shape, dtype=np.float32)
    np.subtract(second, first, where=np.isfinite(first) & np.isfinite(second), out=rise)
    take = (np.abs(rise) > .4) & (np.maximum(first, second) > .35) & interior[:rise.shape[0], :rise.shape[1]]
    rows, cols = np.nonzero(take)
    return rows, cols


def _periodic(rows: Frame, cols: Frame, shape: tuple[int, ...], axis: int) -> bool:
    """A repeated series of parallel faces can agree at the wrong period."""
    normal, along = (rows, cols) if axis == 0 else (cols, rows)
    edges = np.zeros(shape if axis == 0 else shape[::-1], bool)
    edges[normal, along] = True
    return any(np.count_nonzero(edges[step:] & edges[:-step]) >= .8 * len(rows) for step in range(2, 9))


def _contrast(gray: Frame, rows: Frame, cols: Frame, axis: int, local: bool) -> tuple[Frame, MaskBool, MaskBool]:
    edges = np.abs(cv2.Sobel(gray, cv2.CV_16S, axis, 1-axis, ksize=3))
    # Closely packed relief needs a tighter search around the registered
    # boundary. Compare it with two control distances to avoid measuring
    # the next lip as the only background. No search over map offsets.
    span = 4 if local else (6 if axis == 0 else 5)
    strength = cv2.dilate(edges, np.ones((span, 2) if axis == 0 else (2, span), np.uint8))
    np.minimum(strength, 320 if local else 160, out=strength)
    y = (rows+1)*3 - 2*axis if local else (rows+1)*3 + 2*(1-axis)
    x = (cols+1)*3 - 2*(1-axis)
    center = strength[y, x]
    control = np.zeros(len(rows), dtype=np.float32)
    steps = (-10, -6, 6, 10) if local else (-10, 10)
    for d in steps:
        control += strength[y+d*(1-axis), x+d*axis]
    control /= len(steps)
    delta = center - control
    return delta, (center > 32) & (delta > 15), (control > 32) & (delta < -15)


def _supported_faces(normal: Frame, pro: MaskBool, con: MaskBool) -> bool:
    # A long, visibly contradicted face cannot be hidden by votes from
    # other parallel ledges. Require two separate anchors on each axis.
    counts = np.bincount(normal)
    yes = np.bincount(normal, weights=pro)
    no = np.bincount(normal, weights=con)
    if np.any(((counts >= 12) & (no >= counts*.75)) | ((counts >= 4) & (no == counts))):
        return False
    anchors = np.flatnonzero((yes >= 4) & (yes > no) & (yes >= counts*.4))
    return bool(len(anchors) >= 2 and np.ptp(anchors) >= 3)


def terrain_evidence(
    image: Frame, terrain: Frame, cell: int, allow_local: bool = True,
) -> dict[str, float | bool]:
    """Local evidence requires an independent grid or measured camera relief."""
    result: dict[str, float | bool] = {"confirmed": False}
    if (terrain.ndim != 2 or image.ndim != 3 or image.shape[2] != 3 or cell <= 0
            or image.shape[:2] != (terrain.shape[0]*cell, terrain.shape[1]*cell)
            or min(terrain.shape) < 32 or max(terrain.shape) > 512):
        return result
    height, width = terrain.shape
    # Choose partitions from the terrain alone. Occluding a region must
    # never allow the remaining pixels to elect themselves as a whole map.
    kernel = np.ones((11, 11), np.uint8)
    interior = cv2.erode(np.isfinite(terrain).astype(np.uint8), kernel,
                         borderType=cv2.BORDER_CONSTANT, borderValue=(0,)) > 0
    faces = [_faces(terrain, axis, interior) for axis in (0, 1)]
    if any(len(r) < 16 for r, _ in faces):
        return result
    rows, cols = (np.concatenate(p) for p in zip(*faces, strict=True))
    regions = (rows >= height/2).astype(int)*2 + (cols >= width/2)
    local = bool(np.count_nonzero(np.bincount(regions, minlength=4) >= 12) < 3)
    if local:
        # Split the occupied footprint, retaining four separate checks.
        # A single post, rectangular platform or ridge is not a fingerprint.
        if (min(np.ptp(rows), np.ptp(cols)) < 16
                or any(len(np.unique(face[axis])) < 3 for axis, face in enumerate(faces))):
            return result
        regions = (rows >= np.median(rows)).astype(int)*2 + (cols >= np.median(cols))
    if all(_periodic(r, c, terrain.shape, axis) for axis, (r, c) in enumerate(faces)):
        return result

    reduced = cv2.resize(image, (width*3, height*3), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(reduced, cv2.COLOR_BGR2GRAY)
    visible = cv2.erode((gray[1::3, 1::3] > 6).astype(np.uint8), kernel)
    votes = []
    for axis, (r, c) in enumerate(faces):
        delta, pro, con = _contrast(gray, r, c, axis, local)
        missing = visible[r, c] == 0
        delta[missing], pro[missing], con[missing] = 0., False, False
        votes.append((delta, pro, con))

    contrast, support, contrary = (np.concatenate(p) for p in zip(*votes, strict=True))
    counts = np.bincount(regions, minlength=4)
    matches = np.bincount(regions, weights=support, minlength=4)
    conflicts = np.bincount(regions, weights=contrary, minlength=4)
    spread = int(np.count_nonzero((counts >= 12) & (matches >= counts*.4)))
    veto = bool(np.any((counts >= 12) & (conflicts > matches)))
    directions = sum(
        _supported_faces(faces[axis][axis], pro, con) and float(pro.mean()) >= .4 and pro.sum() > con.sum()
        for axis, (_, pro, con) in enumerate(votes)
    )
    share, against, gain = float(np.mean(support)), float(np.mean(contrary)), float(np.mean(contrast))
    result.update(samples=len(rows), regions=spread, support=round(share, 4), conflict=round(against, 4),
                  contrast=round(gain, 2), regional_conflict=veto, local=local, directions=int(directions),
                  confirmed=not veto and (not local or (allow_local and int(directions) == 2)) and spread >= 3
                  and share >= .4 and share >= 2*against and gain >= 15.)
    return result
