"""Geometry of adjacent WASD sweeps. Missing links terminate a measured run."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import pairwise
from statistics import median

import numpy as np

from maapetit.agent.img_types import Frame

from .correlation import Shift, vertical

_MIN_PEAK = .31
_TOLERANCE = 9.
_MIN_RISE = 2.
type Overlap = Callable[[int, int, tuple[int, int, int, int], bool], Shift]
type AddLink = Callable[[int, int, float, float, float, float, str], None]

type Pair = tuple[int, int, int]


def _offsets(ids: Sequence[int], steps: dict[int, float], reverse: bool) -> dict[int, float]:
    order = ids[::-1] if reverse else ids
    known: dict[int, float] = {order[0]: 0.}
    for i, j in pairwise(order):
        dx = steps.get(min(i, j))
        if dx is None:
            break
        known[j] = known[i] + (-dx if reverse else dx)
    return known


def _neighbors(below: list[int], above: list[int], steps: dict[int, float], limit: int) -> list[Pair]:
    """Always test the physical turn. Start a new baseline at the far stop after a gap."""
    pairs = {above[0]: (below[-1], above[0], 0)}
    for reverse in (False, True):
        previous = _offsets(below, steps, not reverse)
        current = _offsets(above, steps, reverse)
        for j, x in current.items():
            if j in pairs:
                continue
            nearest = min(previous, key=lambda i: abs(x-previous[i]))
            rx = round(x-previous[nearest])
            if abs(rx) <= limit:
                pairs[j] = nearest, j, rx
    return [pairs[j] for j in above if j in pairs]


def _consensus(
    samples: list[Pair], trials: list[Shift], min_score: float,
) -> tuple[float, float, int] | None:
    """Distinct tiles on both sides must support the same vertical displacement."""
    votes = [(p, v) for p, v in zip(samples, trials, strict=True) if v[2] >= min_score and v[1] < -_MIN_RISE]
    if len(votes) < 2:
        return None
    groups = [[(p, v) for p, v in votes if abs(v[1]-center[1]) <= _TOLERANCE] for _, center in votes]
    valid = [g for g in groups if len({p[0] for p, _ in g}) >= 2 and len({p[1] for p, _ in g}) >= 2]
    if not valid:
        return None
    best = max(valid, key=lambda g: sum(v[2]**2 for _, v in g))
    dy = median([v[1] for _, v in best])
    if any(len(g) >= len(best) and all(abs(v[1]-dy) > _TOLERANCE for _, v in g) for g in valid):
        return None
    return dy, median([v[2] for _, v in best]), len(best)


def _stop_overlap(
    below: Frame, above: Frame, valid: Frame | None, limit: int,
) -> Shift | None:
    """Check a physical camera stop independently of potentially sheared columns."""
    _, w = below.shape
    start = 0
    if valid is not None:
        xs = np.flatnonzero(valid.all(axis=0))
        if not len(xs):
            return None
        start = int(xs[0])
        if w-start < .5*w or not valid[:, start:].all():
            return None
    shift = vertical(above[:, start:], below[:, start:], None, round(.04*w), limit)
    if shift is None or abs(shift[0]) > 3.:
        return None
    return -shift[0], -shift[1], shift[2]


def connect(
    below: list[int], above: list[int], steps: dict[int, float], width_error: float,
    measure: Overlap, features: Callable[[int], tuple[Frame, Frame]], mask: Frame | None, add_link: AddLink, *,
    limits: tuple[int, int], min_score: float, check_only: bool,
) -> dict[str, float]:
    """Issue one turn constraint only after checking the two measured sweeps."""
    dx, depth = limits
    pairs = _neighbors(below, above, steps, dx)
    sample = pairs if len(pairs) <= 9 else [pairs[t*(len(pairs)-1)//8] for t in range(9)]

    def estimate(soft: bool) -> tuple[float, float, int] | None:
        trials = [measure(i, j, (x-85, x+85, -depth, 1), soft) for i, j, x in sample]
        return _consensus(sample, trials, min_score if soft else _MIN_PEAK)

    turn = estimate(False)
    soft = turn is None
    if soft:
        turn = estimate(True)

    matched_span = width_error <= 25.  # Unknown widths are NaN.
    stops = []
    if turn is None or turn[2]*3 < len(above)*2 or not matched_span:
        for i, j in ((below[-1], above[0]), (below[0], above[-1])):
            shift = _stop_overlap(features(i)[0], features(j)[0], mask, depth)
            if shift:
                stops.append(shift)
        if len(stops) == 2 and min(len(below), len(above)) > 1:
            a, z = stops
            if abs(a[1]-z[1]) > _TOLERANCE:
                raise ValueError("两端纵向重叠冲突")
            if turn is None or abs(turn[0]-a[1]) > _TOLERANCE:
                turn = (.5*(a[1]+z[1]), min(a[2], z[2]), 2)
                soft = True
    if turn is None:
        raise ValueError(f"换行缺少两处独立重叠（候选 {len(sample)} 对）")

    dy, confidence, support = turn
    detail = dict(below=below[-1], above=above[0], votes=support, dy=round(dy, 2), weak=int(soft))
    if check_only:
        return detail
    add_link(below[-1], above[0], 0., dy, confidence, 4., "turn")
    far = below[0], above[-1]
    if matched_span:
        add_link(*far, 0., dy, 1., .5, "boundary")
    ry = round(dy)
    for i, j, x in pairs:
        # One physical pair is one observation even if both templates match.
        if (i, j) == far and len(stops) == 2 and not matched_span:
            continue
        ox, oy, score = measure(i, j, (x-75, x+75, ry-9, ry+9), soft)
        if score >= min_score and abs(oy-dy) < 5.5:
            add_link(i, j, ox, dy, score, score**2, "cross-row")
    if len(stops) == 2 and not matched_span:
        x, _, score = stops[1]
        add_link(*far, x, dy, score, score**2, "cross-row")
    return detail
