"""An observed load grid can arbitrate parallax, never invent a row or a grid period."""
from itertools import chain

import numpy as np
import pytest


def _capture(pitch, *, stagger=0, count=7, artifacts=False):
    width, height = pitch*4, pitch*2
    steps = np.arange(4) * int(pitch*1.28)
    rows, tiles, positions = [], [], []
    for r in range(count):
        row = []
        for x in steps[::1 if not r%2 else -1]:
            row.append(len(tiles))
            rgb = np.full((height, width, 3), 168, np.uint8)
            for edge in range(pitch//3, 9*pitch, pitch):
                offset = edge - x + stagger*r
                if 1 <= offset < width-1:
                    rgb[:, offset-1:offset+2] = [52, 199, 63]
            if artifacts:
                rgb[:, width//3-1:width//3+1] = [39, 183, 59]
            tiles.append(rgb)
            positions.append((x, height*r//3))
        rows.append(row)
    return tiles, rows, np.array(positions, float)


@pytest.mark.parametrize("pitch", [92, 171, 249])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("clutter", [True, False])
def test_grid_lines_must_agree_across_distinct_rows_and_preserve_the_measured_turns(pitch, sign, clutter):
    from maapetit.agent.navigation.stitch.lattice import check_columns

    tiles, rows, xy = _capture(pitch, artifacts=clutter)
    bad = rows[2][1], rows[3][2]
    proposal = xy.copy()
    proposal[list(bad), 0] += sign*round(pitch/5)
    fixes = check_columns(tiles, None, rows, proposal)
    assert set(fixes) == set(bad)
    for i, delta in fixes.items():
        proposal[i, 0] += delta
    np.testing.assert_allclose(proposal, xy, atol=1)
    assert not check_columns(tiles, None, rows, proposal)


@pytest.mark.parametrize("kind", ["blank", "one", "unrelated", "outside", "same_row", "alias", "masked", "row_end"])
def test_lattice_does_not_override_ambiguous_strokes(kind):
    from maapetit.agent.navigation.stitch.lattice import check_columns

    pitch = 143
    tiles, rows, positions = _capture(pitch, stagger=17 if kind == "unrelated" else 0)
    i = rows[3][-1 if kind == "row_end" else 1]
    positions[i, 0] -= pitch * {"outside": .45, "alias": 1.}.get(kind, .2)
    if kind == "blank":
        tiles[i].fill(165)
    if kind == "one":
        tiles[i][:, pitch:] = 156
    if kind == "same_row":
        rows = [list(chain.from_iterable(rows))]
    mask = np.zeros(tiles[0].shape[:2], np.uint8) if kind == "masked" else None
    assert not check_columns(tiles, mask, rows, positions)
