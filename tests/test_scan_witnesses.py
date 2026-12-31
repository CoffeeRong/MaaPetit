"""An independent registration observation has a direction, source and footprint."""
from itertools import pairwise

import numpy as np
import pytest

from maapetit.agent.navigation import _panorama_planar as grid


@pytest.mark.parametrize("delta", [0, 13, 24])
def test_gapped_row_requires_two_real_observations(delta):
    # A weak frame lies between two temporarily obscured neighbours. Only
    # the next pair beyond them shares usable texture. Never copy its step.
    dx, dy, w, h = 180, 93, 640, 262
    rng = np.random.default_rng(94)
    x = [0, dx, 2*dx+delta, 3*dx, 4*dx]
    raw = rng.integers(127, 133, (h+2*dy, w+4*dx, 3), np.uint8)
    cells = [(r, c) for r in range(3) for c in range(5)]
    rows = [list(range(i, i+5)) for i in range(0, 15, 5)]
    tiles = [raw[r*dy:r*dy+h, x[c]:x[c]+w].copy() for r, c in cells]
    for i in (2, 6, 8, 12):
        tiles[i].fill(128)
    mask = np.full((h, w), 255, np.uint8)
    trusted = [(i, j, x[d]-x[c], dy*(s-r), .94)
               for i, (r, c) in enumerate(cells) for j, (s, d) in enumerate(cells)
               if 7 not in (i, j) and (s, d) in ((r, c+1), (r+1, c))]
    original = list(trusted)
    got, kept, summary = grid._solve_grid(tiles, mask, cells, rows, trusted, (dx, dy))
    assert trusted == original
    np.testing.assert_allclose(got[7], (x[2], dy), atol=1)
    assert {(5, 7), (7, 9)}.issubset({edge[:2] for edge in kept})
    assert summary["recovery"]["skipped_neighbor"] == [[5, 7], [7, 9]]
    tiles[9].fill(128)
    with pytest.raises(grid.GridAlignmentError, match="第 2 行第 3 列"):
        grid._solve_grid(tiles, mask, cells, rows, trusted, (dx, dy))


@pytest.mark.parametrize("periodic", [False, True])
def test_failed_grid_explains_why_the_second_peak_is_unsafe(periodic):
    pattern = np.random.default_rng(321).integers(38, 183, (21, 33, 3), dtype=np.uint8)
    if not periodic:
        pattern.fill(128)
    cells = [(r, c) for r in range(3) for c in range(4)]
    rows = [list(range(i, i+4)) for i in range(0, 12, 4)]
    tiles = [np.roll(np.tile(pattern, (12, 16, 1)), (-91*r, -141*c), axis=(0, 1)) for r, c in cells]
    mask = np.full(tiles[0].shape[:2], 255, np.uint8)
    with pytest.raises(grid.GridAlignmentError, match="重复峰" if periodic else "缺少纹理"):
        grid._solve_grid(tiles, mask, cells, rows, [], (171, 114))


@pytest.mark.parametrize("direction", [-1., 1.])
def test_an_original_shore_observation_can_veto_a_replacement(monkeypatch, direction):
    rows = [list(range(i, i+6)) for i in range(0, 18, 6)]
    cells = [(r, c) for r in range(3) for c in range(6)]
    original = [(5, 11, 0., 103., .98)]
    revised = [(i, j, 172. + (direction*5 if i//6 == 1 else 0), 0., .94)
               for row in rows for i, j in pairwise(row)]
    for i in range(12):
        revised.append((i, i+6, direction*5*(i%6)*(1 if i<6 else -1), 103., .92))
    monkeypatch.setattr(grid, "recover_overlaps", lambda *args: (revised, {}))
    raw = np.zeros((258, 550, 3), np.uint8)
    with pytest.raises(grid.GridAlignmentError, match="边端横移"):
        grid._solve_grid([raw]*18, raw[:, :, 0], cells, rows, original, (177, 110))
