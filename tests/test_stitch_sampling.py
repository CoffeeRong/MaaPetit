"""Independent reference checks for memory-bounded compositing."""
import numpy as np
import pytest

from maapetit.agent.navigation.bundle_stitcher import largest_valid_rect
from maapetit.agent.navigation.seam_compositor import _apply_gain


def test_flat_histogram_runs_do_not_change_maximum_area_or_break_ties():
    rng = np.random.default_rng(472)
    for h, w in [(2, 9), (8, 1), (9, 10), (4, 7)]:
        for n in (0, .23, .76, .98, 1.):
            mask = rng.random((h, w)) < n
            best = (0, 0, 0, 0)
            area = 0
            for y in range(1, h+1):
                for end in range(1, w+1):
                    for start in reversed(range(end)):
                        for low in range(y):
                            count = (y-low)*(end-start)
                            if count > area and mask[low:y, start:end].all():
                                area, best = count, (start, low, end, y)
            for m in (mask, mask.astype(np.uint8)*255):
                assert largest_valid_rect(m) == best


@pytest.mark.parametrize("bright", [False, True])
def test_gain_rounding_and_hue_are_unchanged_even_in_clipped_highlights(bright):
    rng = np.random.default_rng(817)
    for w in (1, 17, 638):
        tile = rng.integers(0, 256, (195, w, 3), dtype=np.uint8)
        original = tile.copy()
        factors = rng.uniform(.85, 1.13, size=3).astype(np.float32)
        shading = rng.uniform(.84, 1.7, size=tile.shape[:2]).astype(np.float32)
        expected = tile.astype(np.float32)
        light = shading
        if bright:
            peak = expected.max(axis=2)/255.
            light = shading/(1. + np.maximum(shading-1., 0.)*peak**2)
        expected *= light[:, :, None]
        expected *= factors
        expected *= (255./np.maximum(expected.max(axis=2), 255.))[:, :, None]
        expected = np.rint(expected).clip(0, 255).astype(np.uint8)
        actual = _apply_gain(tile, shading, protect_highlights=bright, balance=factors)
        assert np.array_equal(expected, actual)
        np.testing.assert_array_equal(tile, original)
