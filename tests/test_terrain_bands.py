"""World labels must not depend on processing boundaries or padding."""
import numpy as np
import pytest

from maapetit.agent.navigation.terrain_layers import _detect_cliffs_relative, _downsample_ratio


@pytest.mark.parametrize("limit", [0, 1, 3, 16, 64])
def test_constrained_water_growth_matches_eight_neighbour_reachability(limit):
    from maapetit.agent.navigation.terrain_layers import _grow_water

    rng = np.random.default_rng(394)
    for h, w in [(1, 23), (13, 1), (19, 29)]:
        for density in (0., .17, .58, 1.):
            allowed = (rng.random((h, w)) < density).astype(np.uint8)
            seed = (rng.random((h, w)) < .04).astype(np.uint8)
            seed[0, 0] = 1
            allowed[:, w // 2] = 0
            expected = seed.copy()
            for _ in range(limit):
                border = np.pad(expected, 1)
                step = np.maximum.reduce([border[y:y+h, x:x+w] for y in range(3) for x in range(3)])
                expected |= step & allowed
            origin = seed.copy(), allowed.copy()
            np.testing.assert_array_equal(_grow_water(seed, allowed, limit), expected)
            np.testing.assert_array_equal(origin, (seed, allowed))


@pytest.mark.parametrize("res", [4, 6, 8, 16, 32])
@pytest.mark.parametrize("truncated", [False, True])
def test_grid_fractions_count_every_pixel_including_unobserved_cell_edges(res, truncated):
    h, w = 29 * res - int(truncated), 41 * res - 3 * int(truncated)
    data = np.random.default_rng(res).random((h, w)) > .62
    mask = data[:, ::-1]
    expected = np.array([
        [mask[y:y+res, x:x+res].sum() / (res * res) for x in range(0, w, res)]
        for y in range(0, h, res)
    ], dtype=np.float32)
    np.testing.assert_array_equal(_downsample_ratio(mask, 29, 41, res), expected)


@pytest.mark.parametrize("tier", [3., 9., 14.4, 28.8])
def test_continuous_vertical_and_side_cliffs_survive_any_crop_origin(tier):
    h, w = 1083, 2048
    rng = np.random.default_rng(238)
    lab = np.full((h, w, 3), (172, 128, 128), np.uint8)
    hsv = np.full_like(lab, (94, 30, 220))
    lab[96:-96, :169, 0] = rng.integers(149, 185, (h-192, 169), np.uint8)
    for y in (252, 511, 767, 896):
        lab[y-6:y+7, 8:84, 0] = 74
    lab[123:949, 109:117] = (75, 130, 100)
    hsv[123:949, 109:117] = (118, 160, 180)
    exclude = np.zeros((h, w), bool)
    exclude[:, 53:61] = True
    layers = _detect_cliffs_relative(lab, hsv, exclude, single_tier_px=tier)
    assert np.all(layers[1][235:915, 110:116])
    assert not np.any(layers[0] & layers[1])
    assert not np.any((layers[0] | layers[1]) & exclude)
    for offset in (1, 7, 42, 73):
        shifted = _detect_cliffs_relative(lab[offset:], hsv[offset:], exclude[offset:], single_tier_px=tier)
        for full, part in zip(layers, shifted, strict=True):
            np.testing.assert_array_equal(part[105:], full[offset+105:])
