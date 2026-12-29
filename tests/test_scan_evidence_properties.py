"""Synthetic counterexamples to using a crop, a confidence score or a pulse as geometry."""
from itertools import product

import numpy as np
import pytest

from maapetit.agent.navigation._panorama_overlap import supported_overlaps
from maapetit.agent.navigation._panorama_south import SouthEdge


@pytest.mark.parametrize('case', ['pair', 'one', 'same', 'missing', 'conflict', 'invalid', 'hud'])
def test_raw_dock_water_needs_two_distinct_unobstructed_views(case):
    south = SouthEdge((90, 72, 1120, 398), 1.)
    frames = [np.full((720, 1280, 3), (190, 130, 38), np.uint8) for _ in range(3)]
    if case == 'conflict':
        frames[2][:] = (50, 130, 193)
    if case == 'invalid':
        frames[1][:] = 0
    for index in range(1 if case == 'one' else 3 if case == 'conflict' else 2):
        south.observe(index, 5, frames[index])
    # Coordinates are in the final panorama. The last strip remains observation-only.
    origins = {i: (0 if case == 'same' else i * 60, 0) for i in range(3)}
    evidence = south.evidence(origins, np.eye(3))
    xx, yy = np.meshgrid(np.arange(20), np.arange(8))
    xx += 240 if case == 'hud' else 600
    yy += 600 if case == 'missing' else 445
    got = evidence.water_at(xx, yy)
    assert got.shape == xx.shape
    assert got.all() if case == 'pair' else not got.any()


def test_replacement_must_close_both_axes_even_under_mirrored_displacements():
    cells = [(0, 0), (0, 1), (1, 0), (1, 1)]
    for dx, dy, slip in product((-180., 180.), (-90., 90.), (0., 26., -26.)):
        edge = (0, 1, dx, slip, .8)
        edges = [edge, (1, 3, 0., dy, .8), (0, 2, 0., dy, .8), (2, 3, dx, 0., .8)]
        measured = [(0, 1, 48., 0., .99), *edges[1:]]
        assert supported_overlaps(cells, measured, edges, {(0, 1): edge}, 9.) == (slip == 0)


@pytest.mark.parametrize('fraction', [.12, .25, .51, .62])
@pytest.mark.parametrize('reverse', [False, True])
def test_disjoint_flat_strips_detect_step_without_relaxing_bundle_bounds(fraction, reverse):
    from maapetit.agent.navigation.flat_step import horizontal_shift

    h, w = 232, 510
    shift = int(fraction * w)
    image = np.random.default_rng(214).integers(0, 255, (h, 2*w, 3), dtype=np.uint8)
    a, b = image[:, :w], image[:, shift:w+shift].copy()
    b[:20] = 0
    if reverse:
        a, b = b, a
    found = horizontal_shift(a, b, reverse=reverse)
    assert found == pytest.approx(shift, abs=2)
    for tile in (np.zeros_like(a), np.tile(a[:, :15], (1, w//15, 1))):
        assert horizontal_shift(tile, np.roll(tile, 59, axis=1), reverse=reverse) is None


def test_adjustment_is_bounded_and_needs_agreement():
    from maapetit.agent.navigation.flat_step import calibrated_pulses

    for width in [640, 1070, 1320]:
        for a, b in [(.12, .12), (.19, .51), (.41, .39), (.5, None), (None, None)]:
            shifts = [int(x * width) if x else None for x in (a, b)]
            assert calibrated_pulses(shifts, (width, width // 2), (.160, .140)) is None
        for fraction in [.45, .51, .63]:
            shift = round(width * fraction)
            next_x, next_y = calibrated_pulses([shift, shift+2], (width, width//2), (.160, .140))
            assert .04 <= next_x < .160 and .04 <= next_y < .140
            assert .18 <= shift * next_x / .16 / width < .41
            assert shift * next_y / .16 / (width//2) < .55


@pytest.mark.parametrize('fault', ['none', 'missing', 'reversed', 'vertical', 'texture', 'border', 'plausible'])
def test_disputed_seam_needs_independent_measurements_from_both_rows(monkeypatch, fault):
    from maapetit.agent.navigation import _panorama_overlap as overlap

    cells = list(product(range(3), range(2)))
    positions = [(x * 175., y * 90.) for y, x in cells]
    tiles = [np.full((300, 600, 3), i, np.uint8) for i in range(len(cells))]
    valid = np.ones((300, 600), np.uint8)
    links = [(i, i + 2, 0., 90., .9) for i in range(4) if fault != 'missing' or i < 2]
    proposal = (2, 3, 175., 0., .9)
    measured = [*links, (2, 3, 174. if fault == 'plausible' else 60., 0., .99)]

    def match(a, b, bounds, **kw):
        i, j = int(a[0, 0, 0]), int(b[0, 0, 0])
        left, right = positions[i], positions[j]
        x, y = right[0] - left[0], right[1] - left[1]
        if fault == 'vertical':
            y += 15
        if fault == 'reversed' and i in (4, 5):
            x += 33
        if fault == 'border':
            x = bounds[1]
        return x, y, .38 if fault == 'texture' else .93

    monkeypatch.setattr(overlap, 'match_overlap', match)
    monkeypatch.setattr(overlap, 'extract_features', lambda f: f)
    verified = overlap.cross_row_witnesses(
        tiles, valid, cells, measured, [*links, proposal], {(2, 3): proposal}, 9.,
    )
    assert bool(verified) == (fault == 'none')


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf, -1., 0.])
def test_invalid_step_or_viewport_never_schedules_a_rehome(bad):
    from maapetit.agent.navigation.flat_step import calibrated_pulses

    for pair in [(bad, 540.), (540., bad)]:
        assert calibrated_pulses(pair, (1080, 428), (.16, .14)) is None
    assert calibrated_pulses((540., 540.), (1080, bad), (.16, .14)) is None
    assert calibrated_pulses((540., 540.), (1080, 428), (.16, bad)) is None


@pytest.mark.parametrize("offset", [-130., -42., 42., 130.])
def test_two_replacements_cannot_supply_each_others_only_witness(offset):
    """Two identically wrong horizontal shifts can close a square with zero residual."""
    cells = [(0, 0), (0, 1), (1, 0), (1, 1)]
    a, b = (0, 1, 190. + offset, 0., .91), (2, 3, 190. + offset, 0., .89)
    sides = [(1, 3, 0., 95., .8), (0, 2, 0., 95., .8)]
    measured = [(0, 1, 140., 0., .8), (2, 3, 220., 0., .85), *sides]
    assert not supported_overlaps(cells, measured, [a, b, *sides], {(0, 1): a, (2, 3): b}, 8.)


def test_two_independent_oversteps_may_include_a_shorter_edge_pulse():
    from maapetit.agent.navigation.flat_step import calibrated_pulses

    for size in ((640, 300), (970, 410), (1420, 550)):
        w, h = size
        for steps in ((.66, .48), (.48, .66), (.51, .58)):
            observed = tuple(round(x*w) for x in steps)
            result = calibrated_pulses(observed, size, (.16, .14))
            assert result is not None
            assert all(.18 < dx * result[0] / .16 / w < .42 for dx in observed)
            assert all(dx * result[1] / .16 / h < .57 for dx in observed)


@pytest.mark.parametrize("fault", ["none", "occluded", "periodic", "conflict", "small", "reverse"])
def test_vertical_overshoot_needs_spatially_independent_strips(fault):
    from maapetit.agent.navigation.flat_step import vertical_correction

    for w, h in ((760, 320), (1170, 510)):
        dy = round((.4 if fault == "small" else .69) * h)
        source = np.random.default_rng(h).integers(0, 245, (2*h, w, 3), np.uint8)
        if fault == "periodic":
            source[:] = np.tile(source[:10], (2*h//10, 1, 1))
        before, after = source[dy:dy+h], source[:h].copy()
        mask = np.full((h, w), 255, np.uint8)
        if fault == "reverse":
            before, after = after, before
        elif fault == "conflict":
            after[:, :w*2//3] = source[dy//3:dy//3+h, :w*2//3]
        elif fault == "occluded":
            mask[h//2:, :w*3//4] = 0
        choice = vertical_correction(before, after, mask, .14)
        if fault == "none":
            assert choice and .04 <= choice < .14
            assert .3*h < choice * dy / .14 < .57*h
        else:
            assert choice is None


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("mode", ["tabs", "periodic", "flat", "disagree", "isolated"])
@pytest.mark.parametrize("amount", [.62, .78])
def test_vertical_evidence_survives_local_ambiguity_but_not_a_contradiction(flip, mode, amount):
    from maapetit.agent.navigation.flat_step import vertical_correction

    for w, h in ((720, 300), (1024, 450), (1380, 540)):
        dy = round(amount*h)
        source = np.random.default_rng(w+h).integers(20, 200, (2*h, w, 3), np.uint8)
        cut = 2*w//3
        mask = np.full((h, w), 255, np.uint8)
        if mode == "tabs":
            mask[h//2:, cut:] = 0
        elif mode == "periodic":
            source[:, cut:] = source[np.arange(2*h) % 10, cut:]
        elif mode == "flat":
            source[:, cut:] = 140
        elif mode == "isolated":
            source[:, w//5:] = 140
        before, after = source[dy:dy+h].copy(), source[:h].copy()
        if mode == "disagree":
            shift = dy - round(.19*h)
            after[:, cut:] = source[shift:shift+h, cut:]
        if flip:
            before, after, mask = (np.ascontiguousarray(v[:, ::-1]) for v in (before, after, mask))
        pulse = vertical_correction(before, after, mask, .14)
        if mode in ("disagree", "isolated"):
            assert pulse is None
        else:
            assert pulse is not None
            assert .35*h < dy * pulse / .14 < .55*h


@pytest.mark.parametrize("inverted", [False, True])
@pytest.mark.parametrize("shift", [.61, .74, .82])
def test_soft_shading_cannot_hide_unique_texture_or_create_it(shift, inverted):
    from maapetit.agent.navigation.flat_step import vertical_correction

    for w, h in ((740, 300), (1310, 510)):
        dy = round(shift*h)
        band = 125 + 75*np.sin(np.linspace(0, 6*np.pi, w))
        if inverted:
            band = 255 - band
        smooth = np.broadcast_to(band.astype(np.uint8)[None, :, None], (2*h, w, 3))
        texture = np.random.default_rng(w).integers(0, 21, smooth.shape, dtype=np.uint8)
        for source, unique in ((smooth, False), (smooth + texture, True)):
            before, after = source[dy:dy+h].copy(), source[:h].copy()
            pulse = vertical_correction(before, after, None, .14)
            if unique:
                assert pulse and .35*h < dy * pulse / .14 < .55*h
            else:
                assert pulse is None
