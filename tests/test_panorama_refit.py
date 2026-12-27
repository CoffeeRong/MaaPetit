"""Independent overlap checks and bounded refits on small synthetic panoramas."""
import cv2
import numpy as np
import pytest

from maapetit.agent.navigation import _panorama_planar as grid


def _fit(offsets):
    cells = [(r, c) for r in range(5) for c in range(5)]
    rows = [list(range(start, start+5)) for start in range(0, 25, 5)]
    edges = [
        (i, j, 240 * (nc-c) + offsets.get((i, j), 0), 128 * (nr-r), .49 if (i, j) in offsets else .95)
        for i, (r, c) in enumerate(cells) for j, (nr, nc) in enumerate(cells)
        if (nr, nc) in ((r, c+1), (r+1, c))
    ]
    blank = np.full((268, 640, 3), 127, np.uint8)
    return grid._solve_grid([blank]*25, np.ones(blank.shape[:2], np.uint8), cells, rows, edges, (240, 128))


def test_refit_rejects_a_new_outlier_without_moving_the_grid():
    # The high terrace pulls two measurements over the limit. The first
    # removal exposes a third error that was just inside it.
    positions, edges, quality = _fit({(6, 7): 13, (7, 8): 13, (11, 12): 14})
    first, second, final = quality["fit_rounds"]
    assert [link[:2] for link in first["rejected"]] == [[7, 8], [11, 12]]
    assert second["rejected"][0][:2] == [6, 7]
    assert second["max_px"] > .085 * 128
    assert final["max_px"] < .001 and len(edges) == 37
    assert quality["row_support"] == [5] * 4
    assert positions == [(240*c, 128*r) for r in range(5) for c in range(5)]


@pytest.mark.parametrize("shift, reason", [(20, "异常连接"), (33, "重算后位移仍有冲突")])
def test_many_conflicts_stop_with_the_tile_pair_and_limit(shift, reason):
    offsets = {(i, i+1): shift for i in (0, 2, 6, 8, 10, 12, 16, 18)}
    with pytest.raises(grid.GridAlignmentError, match=rf"图块 \d+→\d+ 残差 .+上限 10\.880.+{reason}"):
        _fit(offsets)


def test_diagonal_support_needs_two_independent_images():
    texture = np.random.default_rng(952).integers(35, 205, (508, 1060, 3), dtype=np.uint8)
    plane = cv2.GaussianBlur(texture, (5, 5), 1.)
    tiles = [
        plane[y:y+268, x:x+640] for x, y in [(0, 0), (240, 0), (180, 120), (420, 120), (0, 240), (240, 240)]
    ]
    valid = np.full((268, 640), 255, np.uint8)
    links = [(1, 3, 180., 120., .9), (3, 5, -180., 120., .9)]
    # An approximate offset may centre a search but cannot replace a pixel measurement.
    suspect = (2, 3, 246., 0., .8)
    checks = grid._cross_check(suspect, links, tiles, valid, 240, 10.2)
    assert [edge[:2] for edge in checks] == [(1, 2), (2, 5)]
    assert [edge[2] for edge in checks] == pytest.approx([-60, 60], abs=.2)
    assert sum(edge[4] for edge in checks) <= 1.
    assert not grid._cross_check(suspect, links[:1], tiles, valid, 240, 10.2)
    tiles[5] = np.zeros_like(tiles[5])
    assert not grid._cross_check(suspect, links, tiles, valid, 240, 10.2)


def test_diagonals_never_replace_missing_same_column_evidence():
    cells = [(r, c) for r in range(2) for c in range(3)]
    edges = [(a, b, 0., 120., 1.) for a, b in [(0, 3), (1, 5), (2, 4)]]
    with pytest.raises(grid.GridAlignmentError, match="可靠列 1/3"):
        grid._verified_rows(cells, edges, [[0, 1, 2], [3, 4, 5]])


@pytest.mark.parametrize("peak, accepted", [
    ((4.1, 214.3, .60), True),
    ((4., 214., .47), False),
    ((4., 217., .94), False),
    ((-16., 83., .90), False),
])
def test_median_recheck_requires_the_same_peak_and_independent_rows(monkeypatch, peak, accepted):
    tile = np.zeros((398, 1120), np.float32)
    valid = np.ones(tile.shape, np.uint8)
    matches = {(0, 3): (4., 214., .42), (1, 4): (2., 216., .85)}
    attempts = []

    def recheck(_a, _b, bounds, **kwargs):
        attempts.append(bounds)
        assert kwargs["valid_mask"] is valid and kwargs["prefer_consistent_patches"]
        return peak

    monkeypatch.setattr(grid, "match_overlap", recheck)
    grid._recheck_noisy_columns(matches, {0: tile}, {3: tile}, valid, 154, 269)
    assert not attempts
    matches[2, 5] = (6., 217., .88)
    grid._recheck_noisy_columns(matches, {0: tile}, {3: tile}, valid, 154, 269)
    assert attempts == [(-154, 154, 6, 269)]
    assert matches[0, 3] == (peak if accepted else (4., 214., .42))
