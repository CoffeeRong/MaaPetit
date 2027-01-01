"""Compact static terrain topology. Search policies and temporary obstacles only remove edges."""
from __future__ import annotations

import math

import cv2
import numpy as np
from numpy.typing import NDArray

from .jump_edges import JumpTable, WALK_STEP_TOL
from .terrain_transitions import TerrainTransitions

type Mask = NDArray[np.bool_]
type Direction = tuple[int, int, float, bool]

# The order is part of the deterministic equal-cost search tie break.
_DIRECTIONS = (
    (0, -1, 1., False), (1, 0, 1., False), (0, 1, 1., False), (-1, 0, 1., False),
    (1, -1, math.sqrt(2.), True), (1, 1, math.sqrt(2.), True),
    (-1, 1, math.sqrt(2.), True), (-1, -1, math.sqrt(2.), True),
)
_PATTERNS = tuple(
    tuple(d for i, d in enumerate(_DIRECTIONS) if flags & (1 << i))
    for flags in range(256)
)


def terrain_neighborhood(
    walkable: Mask, clear: Mask, water: Mask, height: NDArray[np.float32] | None,
) -> tuple[Mask, Mask, Mask, Mask]:
    """Bank, open ground, nearby obstacles and relief on the original raster."""
    if not walkable.size:
        return water, clear, ~walkable, np.zeros_like(walkable)
    near = np.ones((3, 3), np.uint8)
    wide = np.ones((5, 5), np.uint8)
    # A border is neither water nor a continuation of traversable ground.
    bank = cv2.dilate(water.astype(np.uint8), near) > 0
    open_area = cv2.erode(clear.astype(np.uint8), wide, borderType=cv2.BORDER_CONSTANT, borderValue=(0.,)) > 0
    obstacle = cv2.erode(walkable.astype(np.uint8), near, borderType=cv2.BORDER_CONSTANT, borderValue=(0.,)) == 0
    if height is None:
        return bank, open_area, obstacle, np.zeros_like(walkable)
    # Finite samples beyond the walkable graph still identify ledges. Give
    # missing values the identity of each reduction, including at the border.
    known = np.isfinite(height)
    high = cv2.dilate(np.where(known, height, -np.inf), wide, borderValue=(-math.inf,))
    low = cv2.erode(np.where(known, height, np.inf), wide, borderValue=(math.inf,))
    return bank, open_area, obstacle, (high - low) > WALK_STEP_TOL


def _axial(z: NDArray[np.float64], valid: Mask, layers: NDArray[np.float64],
           terrain: TerrainTransitions, dx: int, dy: int) -> Mask:
    h, w = valid.shape
    a, b = np.s_[:h-dy, :w-dx], np.s_[dy:, dx:]
    ok = valid[a] & valid[b] & (np.abs(z[a] - z[b]) <= WALK_STEP_TOL)
    # This is a superset. Safe anchors, direction and per-session policy
    # are checked again when emitting edges, never by modifying the slope.
    for r, c in np.argwhere(ok & (layers[a] != layers[b])):
        x, y = int(c), int(r)
        # The grade predicate is symmetric. No session policy enters this index.
        ok[r, c] = terrain.stair(x, y, dx, dy)
    return ok


def _steps(z: NDArray[np.float64], layers: NDArray[np.float64], east: Mask, south: Mask, level: Mask) -> bytes:
    # All four sides must be ordinary steps on a single floor. Every
    # retained diagonal can therefore be decomposed into two axial steps.
    square = (east[:-1] & east[1:] & south[:, 1:] & south[:, :-1]
              & (layers[1:, :-1] == layers[1:, 1:]) & (layers[:-1, :-1] == layers[1:, 1:])
              & (layers[:-1, 1:] == layers[1:, 1:]))
    down = square & level[:-1, :-1] & level[1:, 1:] & (np.abs(z[:-1, :-1] - z[1:, 1:]) <= WALK_STEP_TOL)
    up = square & level[:-1, 1:] & level[1:, :-1] & (np.abs(z[:-1, 1:] - z[1:, :-1]) <= WALK_STEP_TOL)
    flags = np.zeros(z.shape, np.uint8)
    flags[1:, :] |= south
    flags[:, :-1] |= east.astype('uint8') * 2
    flags[:-1, :] |= south.astype('uint8') * 4
    flags[:, 1:] |= east.astype('uint8') * 8
    flags[1:, :-1] |= up.astype('uint8') * 16
    flags[:-1, :-1] |= down.astype('uint8') * 32
    flags[:-1, 1:] |= up.astype('uint8') * 64
    flags[1:, 1:] |= down.astype('uint8') * 128
    return flags.tobytes()


class TerrainIndex:
    """Linear indices into one frozen grid. The labels can disprove a route, never approve one."""

    def __init__(self, walk: Mask, height: NDArray[np.float32] | None, scale: float,
                 terrain: TerrainTransitions, jumps: JumpTable | None):
        h, w = walk.shape
        valid = walk if height is None else walk & np.isfinite(height)
        z = np.zeros(walk.shape, np.float64) if height is None else np.where(valid, height, 0.).astype(np.float64)
        layers = np.rint(z / max(.1, scale))
        east = _axial(z, valid, layers, terrain, 1, 0)
        south = _axial(z, valid, layers, terrain, 0, 1)
        self._flags = _steps(z, layers, east, south, terrain.level_ground())
        self._walk = walk.tobytes()
        self._levels = tuple(map(int, np.unique(layers[walk]))) or (0,)
        # Geometry needs double precision only until quantization. Never wrap
        # a distant floor into a different layer on an imported grid.
        compact = -32768 <= self._levels[0] and self._levels[-1] <= 32767
        self._layers = memoryview(layers.ravel().astype(np.int16) if compact else layers.ravel())
        self._size = int(np.count_nonzero(walk))
        self._width = w
        self._jumps: dict[int, tuple[tuple[int, float], ...]] = {}
        self._arcs: dict[int, set[int]] = {}
        # Separate adjacent vertices by one link pixel so that the component
        # labeller cannot walk across a missing horizontal or vertical edge.
        lattice = np.zeros((max(1, 2*h-1), max(1, 2*w-1)), np.uint8)
        if walk.size:
            lattice[::2, ::2] = walk
            lattice[1::2, ::2] = south
            lattice[::2, 1::2] = east
        _, groups = cv2.connectedComponents(lattice, connectivity=4)
        labels = self._labels = groups[::2, ::2].flatten()
        if jumps is not None:
            for src, links in jumps.by_src.items():
                u = int(src)
                if not 0 <= u < walk.size or not labels[u]:
                    continue
                options = []
                y, x = divmod(u, w)
                for dst, cost, kind in links:
                    v = int(dst)
                    if not 0 <= v < walk.size or not labels[v]:
                        continue
                    yy, xx = divmod(v, w)
                    if abs(x-xx) + abs(y-yy) != 1 or abs(layers[y, x] - layers[yy, xx]) != 1:
                        continue
                    if not jumps.matches_step(kind, float(z[yy, xx] - z[y, x]), cost):
                        continue
                    options.append((v, float(cost)))
                    if labels[u] != labels[v]:
                        self._arcs.setdefault(int(labels[u]), set()).add(int(labels[v]))
                if options:
                    self._jumps[u] = tuple(options)

    def __len__(self) -> int:
        return self._size

    def indices(self):
        return (i for i, value in enumerate(self._walk) if value)

    def locate(self, col: int, row: int) -> int | None:
        i = row * self._width + col
        if 0 <= col < self._width and 0 <= i < len(self._walk) and self._walk[i]:
            return i
        return None

    def index(self, col: int, row: int, layer: int) -> int:
        i = self.locate(col, row)
        if i is None or layer != self._layers[i]:
            raise KeyError((col, row, layer))
        return i

    def levels(self) -> tuple[int, ...]:
        return self._levels

    def layer(self, i: int) -> int:
        return int(self._layers[i])

    def walks(self, i: int) -> tuple[Direction, ...]:
        return _PATTERNS[self._flags[i]]

    def jumps(self, i: int) -> tuple[tuple[int, float], ...]:
        return self._jumps.get(i, ())

    def may_reach(self, source: int, target: int) -> bool:
        a, b = int(self._labels[source]), int(self._labels[target])
        if a == b:
            return True
        seen = {a}
        todo = [a]
        while todo:
            for nxt in self._arcs.get(todo.pop(), ()):
                if nxt == b:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return False
