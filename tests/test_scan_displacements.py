"""Optical evidence for a turn must be independent of commanded travel."""
from itertools import pairwise

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation import _panorama_planar as grid, bundle_stitcher as bundle, flat_step


def _plane(w, h, seed, kind):
    rng = np.random.default_rng(seed)
    if kind == "blank":
        mono = np.full((h, w), 134, np.uint8)
    elif kind == "periodic":
        repeat = rng.integers(110, 155, (17, 23), dtype=np.uint8)
        mono = np.tile(repeat, (1+h//17, 1+w//23))[:h, :w]
    else:
        mono = rng.integers(129, 132, (h, w), dtype=np.uint8)
    return cv2.cvtColor(mono, cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize("flip", [True, False])
@pytest.mark.parametrize("dx,dy", [(157, 94), (182, 112)])
def test_unique_low_contrast_still_measures_both_axes(flip, dx, dy):
    h, w = 272, 526
    cells = [(r, c) for r in range(3) for c in (range(3) if r % 2 == 0 else reversed(range(3)))]
    source = _plane(w+2*dx, h+2*dy, dx, "faint")
    if flip:
        source = source[:, ::-1].copy()
    tiles = [source[r*dy:r*dy+h, c*dx:c*dx+w] + np.uint8(i % 3) for i, (r, c) in enumerate(cells)]
    # No cell step equals the proposed drag. Rounding a prediction would be wrong.
    image, meta = grid.stitch_zoom_grid(tiles, cells, np.eye(3), step=(190, 120), scale=1., canvas_limit=(1400, 900))
    assert np.allclose(image.shape[:2], source.shape[:2], atol=4)
    origins = np.cumsum(meta["stitch_quality"]["offsets_px"], axis=0)
    np.testing.assert_allclose(origins, [(c*dx, r*dy) for r, c in cells], atol=1)


@pytest.mark.parametrize("kind", ["blank", "periodic", "unrelated"])
def test_a_smooth_or_non_unique_lattice_cannot_witness_its_own_motion(kind):
    h, w = 250, 496
    cells = [(r, c) for r in range(3) for c in range(4)]
    table = _plane(2*w, 2*h, 51, kind)
    raw = [table[85*r:85*r+h, 145*c:145*c+w] for r, c in cells]
    if kind == "unrelated":
        raw = [_plane(w, h, i, kind) for i in range(len(raw))]
    with pytest.raises(grid.GridAlignmentError):
        grid.stitch_zoom_grid(raw, cells, np.eye(3), step=(166, 108), scale=1., canvas_limit=(1600, 900))


@pytest.mark.parametrize("reflection", [False, True])
def test_single_isolated_tile_needs_independent_surviving_links(reflection):
    h, w, dx, dy = 258, 480, 149, 92
    cells = [(r, c) for r in range(3) for c in range(5)]
    rows = [list(range(5*r, 5*r+5)) for r in range(3)]
    image = _plane(w+4*dx, h+2*dy, 370, "faint")
    if reflection:
        image = image[:, ::-1].copy()
    tiles = [image[r*dy:r*dy+h, c*dx:c*dx+w] for r, c in cells]
    measured = [(i, j, dx*(b-c), dy*(a-r), .93)
                for i, (r, c) in enumerate(cells) for j, (a, b) in enumerate(cells)
                if (a, b) in ((r+1, c), (r, c+1)) and 7 not in (i, j)]
    mask = np.full((h, w), 255, np.uint8)
    for wrong in (np.full_like(tiles[7], 130), _plane(w, h, 13, "faint")):
        with pytest.raises(grid.GridAlignmentError):
            grid._solve_grid([*tiles[:7], wrong, *tiles[8:]], mask, cells, rows, measured, (175, 107))
    positions, links, _ = grid._solve_grid(tiles, mask, cells, rows, measured, (175, 107))
    assert sum(7 in e[:2] for e in links) >= 2
    np.testing.assert_allclose(positions, [(c*dx, r*dy) for r, c in cells], atol=1)


@pytest.mark.parametrize("reverse", [True, False])
def test_reliable_shore_axis_must_survive_terrace_parallax(reverse):
    # A raised lip lengthens three horizontal measurements. Discarding the
    # vertical outlier's X component would shear the shore by over half a cell.
    cells = [(r, c) for r in range(4) for c in range(7)]
    rows = [list(range(r*7, r*7+7)) for r in range(4)]
    weak = {1, 2, 3} if reverse else {2, 3, 4}
    end = 0 if reverse else 6
    measured = []
    for i, (r, c) in enumerate(cells):
        if c < 6:
            skew = r == 1 and c in weak
            measured.append((i, i+1, 200. + 14*skew, 0., .60 if skew else .94))
        if r < 3 and (c in (0, 6) or c not in ({1, 2} if reverse else {4, 5})):
            measured.append((i, i+7, 0., 116. + 19*(c == end and r in (0, 1)), .97))
    blank = np.zeros((274, 565, 3), np.uint8)
    positions, _, _ = grid._solve_grid([blank]*len(cells), np.ones(blank.shape[:2], np.uint8),
                                      cells, rows, measured, (215, 116))
    for upper, lower in pairwise(rows):
        assert abs(positions[upper[end]][0] - positions[lower[end]][0]) < 8


@pytest.mark.parametrize("dx,dy", [(143, 91), (122, 84)])
def test_serpentine_turns_do_not_accumulate_unmeasured_widths(monkeypatch, dx, dy):
    h, w = 262, 540
    plane = _plane(w+3*dx, h+2*dy, 101, "faint")
    # Half of the scene has strong detail. The other half is low contrast,
    # including both the outgoing tile and the return at the east stop.
    plane[:, :2*dx] = np.random.default_rng(dx).integers(25, 220, plane[:, :2*dx].shape, dtype=np.uint8)
    rows = [[plane[y:y+h, c*dx:c*dx+w].copy() for c in (range(4) if r != 1 else reversed(range(4)))]
            for r, y in enumerate((2*dy, dy, 0))]
    monkeypatch.setattr(bundle, "_rectified_planes", lambda tiles, mask, obs: (tiles, mask, w/2, 0.))
    bundle.check_first_turn(rows[:2], phase_response_min=.55, tile_valid_mask=None)
    _, _, meta = bundle.stitch_serpentine_rows(rows)
    assert meta["verified_tiles"] == 12
    orig = np.array(meta["origins"])
    for i, row in enumerate(meta["row_ids"]):
        np.testing.assert_allclose(np.diff(orig[row, 0]), (-1)**i * dx, atol=1.5)
        np.testing.assert_allclose(orig[row, 1], (2-i)*dy, atol=1.5)


@pytest.mark.parametrize("fraction", [.48, .55, .62])
def test_pulse_calibration_requires_unique_independent_weak_overlaps(monkeypatch, fraction):
    h, w = 282, 670
    shift = round(w*fraction)
    monkeypatch.setattr(flat_step, "rectify_tiles", lambda tiles, **kw: (tiles, 0.))
    for kind in ("blank", "periodic", "faint"):
        source = _plane(w+2*shift, h, 931, kind)
        tiles = [source[:, x:x+w] for x in (0, shift, 2*shift)]
        found = flat_step.probe_steps(tiles, None, (.16, .14))
        if kind == "faint":
            assert found and .18*w < shift*found[0]/.16 < .42*w and .04 <= found[1] < .14
        else:
            assert found is None


@pytest.mark.parametrize("turn", [2, 4])
def test_late_overshoot_stops_before_next_row_with_calibration_evidence(tmp_path, turn):
    from maapetit.agent.action._flat_wasd import capture_wasd
    from tests.test_bundle_stitcher_bpp import _FakeScrollMapRuntime, _make_textured_island

    class VariableCamera(_FakeScrollMapRuntime):
        turns = 0

        def hold_key(self, key, seconds):
            if key == "forward":
                self.turns += 1
                if self.turns == turn:
                    seconds = .35
            return super().hold_key(key, seconds)

    rt = VariableCamera(_make_textured_island(1950, 2360, seed=47))
    points = []
    assert not capture_wasd(rt, on_capture=lambda r, c: points.append((r, c)), failed_tiles=tmp_path)
    assert rt.turns == turn and min(r for r, _ in points) == -turn
    assert len(list(tmp_path.glob("tile_*.png"))) == len(points)
    assert any(f"{turn}/{turn+1}" in msg and "保留" in msg for msg in rt.logs)
    assert any("px" in msg and "ms" in msg for msg in rt.logs)


@pytest.mark.parametrize("drift", [-12, 11])
def test_a_small_side_shift_during_an_overshoot_needs_separate_matching_bands(drift):
    h, w = 454, 926
    dy = round(.76*h)
    scene = _plane(w+40, 2*h, 143, "faint")
    before = scene[dy:dy+h, 20:20+w]
    after = scene[:h, 20+drift:20+drift+w].copy()
    decision = flat_step.probe_vertical(before, after, None, .14)
    assert decision and .35*h < dy*decision/.14 < .55*h
    after[:, :w//2] = scene[dy//2:dy//2+h, 20:20+w//2]
    assert flat_step.probe_vertical(before, after, None, .14) is None


def test_timing_excludes_settle_and_controller_acknowledgments():
    from contextlib import contextmanager
    from maapetit.agent.action._flat_wasd import _hold

    class Camera:
        stopped = False
        elapsed = 0.

        def sleep(self, duration):
            self.elapsed += duration

        def wait(self, duration):
            self.elapsed += duration + .016

        @contextmanager
        def pressed_keys(self, keys):
            assert list(keys) == ["forward"]
            self.sleep(.06)
            try:
                yield self
            finally:
                self.sleep(.023)

        def capture(self):
            self.sleep(.02)
            return np.ones((60, 120, 3), np.uint8)

    camera = Camera()
    elapsed = []
    assert _hold(camera, "up", .11, .22, timing=elapsed.append, clock=lambda: camera.elapsed) is not None
    assert elapsed == pytest.approx([.126])
    assert camera.elapsed == pytest.approx(.449)


@pytest.mark.parametrize("other", [None, 44, 165])
def test_turn_fast_path_cannot_silence_a_missing_or_conflicting_shore(other):
    h, w = 360, 742
    # Four stripes at one shore can outvote an equally real observation at
    # the other shore. Disagreement requires the full paired-row check.
    plane = _plane(2*w, 2*h, 1869, "faint")
    below = [plane[128:128+h, :w], plane[128:128+h, w:]]
    above = [plane[:h, w:], plane[:h, :w]]
    assert flat_step.turn_shift(below, above, None) == pytest.approx(128, abs=2)
    if other is None:
        above[1] = np.zeros_like(above[1])
    else:
        below[0] = plane[other:other+h, :w]
        above[1] = above[1].copy()
        above[1][:, w//4:] = 0
    assert flat_step.turn_shift(below, above, None) is None


def test_calibration_survives_reanchor_but_probes_do_not_become_tiles(tmp_path):
    import json
    from maapetit.agent.action._flat_wasd import capture_wasd, dump_scan_tiles
    from tests.test_bundle_stitcher_bpp import _FakeScrollMapRuntime, _make_textured_island

    class FastCamera(_FakeScrollMapRuntime):
        def hold_key(self, key, seconds):
            return super().hold_key(key, seconds*3.)

    rows = capture_wasd(FastCamera(_make_textured_island(2780, 1430, seed=111)))
    assert rows and dump_scan_tiles(rows, tmp_path, "scan")
    report = json.loads((tmp_path/"scan"/"calibration.json").read_text(encoding="utf-8"))
    probe = report["horizontal"]
    assert probe["requested_ms"] == 160 and probe["held_ms"] == []
    assert len(probe["shift_px"]) == 2 and min(probe["shift_px"]) > .42*rows[0][0].shape[1]
    assert report["applied_ms"][0] < 160 and report["applied_ms"][1] < 140
    assert len(list((tmp_path/"scan").glob("tile_*.png"))) == sum(map(len, rows))
