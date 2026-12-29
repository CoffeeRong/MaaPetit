"""Geometry evidence for V2 terrain transitions, independent of the search policy."""

from __future__ import annotations

import math
import numpy as np
from numpy.typing import NDArray

from .jump_edges import LEVEL_M, WALK_STEP_TOL


class TerrainTransitions:
    """Use graded approaches for stairs. A single height discontinuity is a ledge."""

    def __init__(self, heights: NDArray[np.float32] | None, dry: NDArray[np.bool_]) -> None:
        self._height = heights
        self._dry = dry
        self._rows, self._cols = dry.shape
        self._slopes = np.zeros_like(dry)
        if heights is not None:
            # Only a *walkable* gradient is a tread. Ledges cannot supply it.
            for axis in (0, 1):
                delta = np.abs(np.diff(heights, axis=axis))
                along = (delta > .06) & (delta <= WALK_STEP_TOL)
                if axis:
                    self._slopes[:, 1:] |= along
                    self._slopes[:, :-1] |= along
                else:
                    self._slopes[1:] |= along
                    self._slopes[:-1] |= along

    def level_ground(self) -> NDArray[np.bool_]:
        """A diagonal cannot start or end on a graded approach."""
        return ~self._slopes

    def on_grade(self, col: int, row: int) -> bool:
        return bool(self._slopes[row, col])

    def _sample(self, x: int, y: int) -> float | None:
        if (self._height is None or not 0 <= x < self._cols or not 0 <= y < self._rows
                or not self._dry[y, x]):
            return None
        val = float(self._height[y, x])
        return val if math.isfinite(val) else None

    def _profile(self, x: int, y: int, dx: int, dy: int) -> tuple[float, float, float, float] | None:
        a = self._sample(x - dx, y - dy)
        b = self._sample(x, y)
        c = self._sample(x + dx, y + dy)
        d = self._sample(x + dx * 2, y + dy * 2)
        if a is None or b is None or c is None or d is None:
            return None
        return a, b, c, d

    def stair(self, x: int, y: int, dx: int, dy: int) -> bool:
        """The ramp must continue on both sides, along the direction of travel."""
        profile = self._profile(x, y, dx, dy)
        if profile is None:
            return False
        a, b, c, d = profile
        sign = 1 if c > b else -1
        return (abs(c - b) <= WALK_STEP_TOL and -.035 <= (b - a) * sign <= WALK_STEP_TOL
                and -.035 <= (d - c) * sign <= WALK_STEP_TOL and (d - a) * sign >= LEVEL_M * .65)

    def margin_cost(self, x: int, y: int, dx: int, dy: int) -> float:
        """A central lane leaves room for error on both sides of the stairs."""
        return sum(.95 for sign in (-1, 1)
                   if not self.stair(x + sign * dy, y - sign * dx, dx, dy))

    def jump(self, x: int, y: int, dx: int, dy: int, *, takeoff_seam: bool, landing_seam: bool) -> bool:
        """Validate a directed cache link. Never infer a jump solely from a cliff."""
        if abs(dx) + abs(dy) != 1:
            return False
        profile = self._profile(x, y, dx, dy)
        if profile is None:
            return False
        a, b, c, d = profile
        # A double step shares an intermediate seam with a second validated step.
        return (abs(abs(c - b) - LEVEL_M) <= .055
                and (abs(b - a) <= WALK_STEP_TOL or takeoff_seam)
                and (abs(d - c) <= WALK_STEP_TOL or landing_seam))
