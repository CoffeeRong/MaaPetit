"""Regression for repeated texture peaks, using a synthetic serpentine scan."""
from itertools import pairwise

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation import _panorama_planar as grid
from maapetit.agent.navigation._panorama_overlap import remeasure_overlaps, supported_overlaps


def _scan(short):
    sx, sy = 200, 104
    world = np.random.default_rng(938).integers(20, 230, (12*sy, 1500, 3), np.uint8)
    world = cv2.GaussianBlur(world, (5, 5), 1.1)
    cells, rows, tiles, origins = [], [], [], []
    for r in range(10):
        row = []
        for col in (range(6) if r % 2 == 0 else reversed(range(6))):
            x = col * sx
            if col == 5 or (col > 0 and r % 2):
                x -= sx-short
            y = r * sy
            row.append(len(cells))
            cells.append((r, col))
            origins.append((x, y))
            tiles.append(world[y:y+256, x:x+500])
        rows.append(sorted(row, key=cells.__getitem__))
    pairs = [p for row in rows for p in pairwise(row)]
    pairs += [p for a, b in pairwise(rows) for p in zip(a, b, strict=True)]
    edges = [(i, j, origins[j][0]-origins[i][0], origins[j][1]-origins[i][1], .92) for i, j in pairs]
    mask = np.full(tiles[0].shape[:2], 255, np.uint8)
    return tiles, mask, cells, rows, edges, (sx, sy), origins


@pytest.mark.parametrize("short", [94, 161])
def test_multiple_high_peaks_need_raw_overlaps_and_closed_loops(short):
    tiles, mask, cells, rows, edges, step, origins = _scan(short)
    bad = {(rows[r][c], rows[r][c+1]) for r, c in [(1, 1), (3, 4), (4, 1), (4, 2), (6, 4), (7, 3)]}
    bad.add((rows[4][2], rows[5][2]))
    corrupted = [(i, j, x-72, y, .98) if (i, j) in bad else (i, j, x, y, w) for i, j, x, y, w in edges]
    before = corrupted.copy()
    positions, kept, quality = grid._solve_grid(tiles, mask, cells, rows, corrupted, step)
    assert corrupted == before and positions == origins and len(kept) == len(edges)
    assert {tuple(record["pair"]) for record in quality["overlap_rechecks"]} == bad
    assert quality["residual_max_px"] < 1
    assert "重测" in grid.format_grid_fit(quality)[0]
    # Priors alone must not create a measurement.
    with pytest.raises(grid.GridAlignmentError):
        grid._solve_grid([np.zeros_like(tiles[0])]*len(tiles), mask, cells, rows, corrupted, step)


def test_correct_short_stroke_does_not_trigger_a_retry(monkeypatch):
    tiles, mask, cells, rows, edges, step, expected = _scan(39)
    monkeypatch.setattr(grid, "remeasure_overlaps", lambda *a: pytest.fail("unnecessary recheck"))
    positions, _, quality = grid._solve_grid(tiles, mask, cells, rows, edges, step)
    assert positions == expected and "overlap_rechecks" not in quality
    with pytest.raises(grid.GridAlignmentError, match="置信度无效"):
        grid._solve_grid(tiles, mask, cells, rows, [*edges, (0, 1, np.nan, 0., 1.)], step)


def test_missing_peer_rows_and_search_boundary_cannot_supply_observations(monkeypatch):
    tiles, mask, cells, rows, edges, step, _ = _scan(141)
    corrupt = [(0, 1, 45., 0., .91), *edges[1:]]
    calls = []

    def boundary(a, b, bounds, **kwargs):
        calls.append(bounds)
        return bounds[0], 0., .99

    monkeypatch.setattr("maapetit.agent.navigation._panorama_overlap.match_overlap", boundary)
    assert not remeasure_overlaps(tiles, mask, cells, rows, corrupt[:30], step, 9.)
    assert not calls
    assert not remeasure_overlaps(tiles, mask, cells, rows, corrupt, step, 9.)
    assert len(calls) == 1


def test_a_coherent_but_unanchored_or_disconnected_proposal_still_fails():
    cells = [(0, 0), (0, 1), (1, 0), (1, 1)]
    good = [(0, 1, 200., 0., .8), (1, 3, 0., 100., .8), (0, 2, 0., 100., .8), (2, 3, 200., 0., .8)]
    peaks = {e[:2]: e for e in good}
    bad = [(0, 1, 48., 0., .99), *good[1:]]
    assert not supported_overlaps(cells, bad, good, peaks, 9.)
    single = {(0, 1): good[0]}
    assert not supported_overlaps(cells, bad, good[:-1], single, 9.)
    assert not supported_overlaps(cells, good, good, single, 9.)
    assert supported_overlaps(cells, bad, good, single, 9.)
