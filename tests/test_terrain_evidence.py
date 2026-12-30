"""Equal shorelines, map labels and dimensions never prove a terrain match."""
import cv2
import numpy as np
import pytest


def _island(rows, cols, seed):
    # Independent plateaus. None of the outside edges encode the interior layout.
    rng = np.random.default_rng(seed)
    grid = np.zeros((rows, cols), np.float32)
    for row in range(13, rows-18, 27):
        for col in range(13, cols-18, 29):
            y, x = (int(i) for i in rng.integers(-4, 5, size=2))
            grid[row+y:row+y+11, col+x:col+x+12] = rng.choice([1.2, 2.4, 3.6])
    grid[:5] = grid[-5:] = np.nan
    grid[:, :5] = grid[:, -5:] = np.nan
    return grid


@pytest.mark.parametrize("cell", [8, 16, 24])
@pytest.mark.parametrize("rows,cols", [(96, 144), (176, 112)])
def test_inland_evidence_is_scale_independent_and_translation_sensitive(cell, rows, cols):
    from maapetit.agent.navigation.terrain_evidence import terrain_evidence

    for seed in (5, 12, 93):
        levels = _island(rows, cols, seed)
        colors = np.where(np.isfinite(levels), np.where(levels > .5, 217, 74), 33).astype(np.uint8)
        mono = cv2.resize(colors, (cols * cell, rows * cell), interpolation=cv2.INTER_NEAREST)
        image = cv2.cvtColor(mono, cv2.COLOR_GRAY2BGR)
        baseline = image.copy()
        for variant in (image, cv2.convertScaleAbs(image, alpha=.58, beta=24)):
            assert terrain_evidence(variant, levels, cell)["confirmed"]
        for wrong in (np.roll(levels, (5, -6), axis=(0, 1)), np.fliplr(levels), np.zeros_like(levels)):
            assert not terrain_evidence(image, wrong, cell)["confirmed"]
        assert not terrain_evidence(np.full_like(image, 160), levels, cell)["confirmed"]
        np.testing.assert_array_equal(image, baseline)


def test_a_single_decorated_corner_or_only_shoreline_evidence_is_insufficient():
    from maapetit.agent.navigation.terrain_evidence import terrain_evidence

    heights = _island(128, 128, 36)
    for colors in (np.isfinite(heights), heights > 1):
        image = cv2.resize(colors.astype(np.uint8)*170 + 32, (1024, 1024), interpolation=cv2.INTER_NEAREST)
        if np.any(colors & (heights == 0)):
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        else:
            image[270:] = image[:, 270:] = 32
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        assert not terrain_evidence(image, heights, 8)["confirmed"]


@pytest.mark.parametrize("extent", [32, 61, 154])
def test_outermost_eligible_cliffs_and_nonfinite_voids_are_safe(extent):
    from maapetit.agent.navigation.terrain_evidence import terrain_evidence

    levels = (np.indices((extent, extent)).sum(axis=0) % 2).astype(np.float32)
    image = np.full((extent * 6, extent * 6, 3), 120, np.uint8)
    for void in (None, np.inf, -np.inf, np.nan):
        if void is not None:
            levels[1:3, 1:3] = void
        with np.errstate(invalid="raise"):
            assert not terrain_evidence(image, levels, 6)["confirmed"]


@pytest.mark.parametrize("seed", [5, 12, 93, 112])
@pytest.mark.parametrize("occluded", [False, True])
def test_distributed_missing_detail_is_distinct_from_a_contradictory_region(seed, occluded):
    from maapetit.agent.navigation.terrain_evidence import terrain_evidence

    levels = _island(160, 160, seed)
    rows, cols = np.indices(levels.shape)
    pixels = np.where(levels > .5, 205, 75).astype(np.uint8)
    if occluded:
        # Half of the plateaus lack texture, distributed throughout the map.
        pixels[(rows//27 + cols//29) % 2 == 1] = 75
    else:
        # Exact agreement on three quadrants cannot excuse a displaced fourth.
        pixels[80:, 80:] = np.roll(pixels, (3, 3), axis=(0, 1))[80:, 80:]
    image = cv2.resize(pixels, (1280, 1280), interpolation=cv2.INTER_NEAREST)
    proof = terrain_evidence(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), levels, 8)
    assert proof["confirmed"] is occluded
