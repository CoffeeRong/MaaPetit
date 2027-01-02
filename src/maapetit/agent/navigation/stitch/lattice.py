"""Use ground-level load lines to audit parallax in an already connected sweep."""
from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

from maapetit.agent.img_types import Frame


def supported_step(
    k: int, row: Sequence[int], measurements: Sequence[tuple[float, float, float]],
    verified: Sequence[set[int]], starts: Frame, tolerance: float,
) -> bool:
    """A bridge fits with zero residual. Check closure without using that bridge."""
    a, b = row[k:k+2]
    if b not in verified[a]:
        return True  # Discarded by the solver, connectivity was checked separately.
    if len(verified[a]) == 1 and len(verified[b]) > 1:
        adjacent = k-1
    elif len(verified[b]) == 1 and len(verified[a]) > 1:
        adjacent = k+1
    else:
        reached = {a}
        todo = list(verified[a] - {b})
        while todo:
            node = todo.pop()
            if node == b:
                return True
            if node not in reached:
                reached.add(node)
                todo.extend(verified[node] - reached)
        return False
    if not 0 <= adjacent < len(row)-1:
        return False
    # A leaf needs a separate, measured overlap with its other neighbour,
    # already anchored to a different row. Never promote it to a solver edge.
    u, v = row[adjacent:adjacent+2]
    other = u if adjacent < k else v
    dx, _, score = measurements[adjacent]
    return bool(score >= .3 and verified[other].difference(row)
                and abs(starts[v]-starts[u]-dx) <= tolerance)


def _peaks(signal: Frame, minimum: float, radius: int) -> Frame:
    maximum = cv2.dilate(signal, np.ones((2*radius+1, 1), np.uint8)).ravel()
    peaks = np.flatnonzero((signal >= minimum) & (signal == maximum))
    return np.array([part.mean() for part in np.split(peaks, np.flatnonzero(np.diff(peaks) > radius)+1)
                     if len(part)])


def _lines(tile: Frame, mask: Frame | None) -> Frame:
    # These views have already been perspective-corrected. Sample columns
    # directly at 1/4 row density instead of repeating the Hough transform.
    b, g, r = cv2.split(tile[::4])
    green = cv2.addWeighted(g, 1., r, .45, 0., dtype=cv2.CV_32F)
    cv2.addWeighted(green, 1., b, -1.45, 0., green, dtype=cv2.CV_32F)
    active = ((green > cv2.boxFilter(green, -1, (19, 1)) + 10)
              & (cv2.subtract(g, b) > 10) & (cv2.subtract(g, r) > 7))
    if mask is not None:
        active &= mask[::4] > 0
    return _peaks(active.mean(axis=0), .12, 9)


def _correction(reference: Frame, pitch: float, observed: Frame) -> float:
    delta = reference[:, None] - observed[None, :]
    anchors, peaks = np.nonzero(np.abs(delta) < pitch/3)
    shifts = delta[anchors, peaks]
    if len(shifts) < 3:
        return 0.
    # Three distinct lines must favour the same small signed correction.
    # A half-period ambiguity or two comparable clusters is not a fix.
    agree = np.abs(shifts[:, None] - shifts[None, :]) <= pitch*.03
    best = agree[agree.sum(axis=1).argmax()]
    if len(np.unique(anchors[best])) < 3 or len(np.unique(anchors[~best])) >= 3:
        return 0.
    change = float(np.median(shifts[best]))
    return change if abs(change) > pitch/16 else 0.


def check_columns(
    tiles: Sequence[Frame], mask: Frame | None, rows: Sequence[Sequence[int]], positions: Frame,
) -> dict[int, float]:
    """A vote belongs to a row, even if several overlapping tiles see the same line."""
    if len(rows) < 5:
        return {}
    starts = np.rint(positions[:, 0] - positions[:, 0].min()).astype(int)
    width = tiles[0].shape[1]
    local = [_lines(tile, mask) for tile in tiles]
    # A stationary HUD bar moves with every tile origin. Remove it before
    # collecting votes in world coordinates.
    occupancy = np.bincount(np.rint(np.concatenate(local)).astype(int), minlength=width)
    fixed = np.convolve(occupancy, np.ones(5), "same") > len(tiles)*.5
    lines = [xs[~fixed[np.rint(xs).astype(int)]] + x for xs, x in zip(local, starts, strict=True)]
    votes = np.zeros((len(rows), int(starts.max())+width), np.uint8)
    for r, row in enumerate(rows):
        for i in row:
            votes[r, np.rint(lines[i]).astype(int)] = 1
    counts = cv2.dilate(votes, np.ones((1, 11), np.uint8)).sum(axis=0, dtype=float)
    reference = _peaks(counts, max(4., len(rows)*.35), 20)
    if len(reference) < 5:
        return {}
    gaps = np.diff(reference)
    pitch = float(np.median(gaps))
    if not width/8 < pitch < width/3 or np.mean(np.abs(gaps-pitch) <= pitch*.08) < .7:
        return {}
    changes = {}
    for row in rows:
        # The two physical stops constrain the row, and are never moved by
        # periodic detail. A proposed correction cannot reorder the path.
        for k, i in enumerate(row[1:-1], 1):
            correction = _correction(reference, pitch, lines[i])
            if correction:
                changes[i] = correction
        for a, b in zip(row, row[1:]):
            before = starts[b]-starts[a]
            after = before + changes.get(b, 0.) - changes.get(a, 0.)
            if before*after <= 0 or abs(after) > width*.43:
                return {}
    return changes
