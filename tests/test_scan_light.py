"""Colour and exposure regressions use synthetic tiles without player data."""
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_south import _bridge_water
from maapetit.agent.navigation._panorama_sweep import border_land_ratio
from maapetit.agent.navigation._panorama_water import SeaModel, _quiet_rim, open_water
from maapetit.agent.navigation._scan_exposure import tile_balance
from maapetit.agent.navigation.seam_compositor import _apply_gain, _canopy_mask


def tile(bgr):
    return np.full((108, 192, 3), bgr, np.uint8)


@pytest.mark.parametrize("bgr", [(46, 81, 57), (104, 118, 45), (99, 60, 16)])
def test_robust_rim_learning_across_lighting(bgr):
    water = tile(bgr)
    shore = water.copy()
    shore[:, 61:83] = (76, 181, 232)
    shore[::13, ::17] = (235, 237, 244)
    model = SeaModel.learn([shore])
    assert model is not None
    assert open_water(water, model=model).all()
    assert border_land_ratio(water, "left", model=model) == 0
    for dry in [(157, 235, 244), (76, 181, 232), (29, 142, 51), (0, 0, 0)]:
        assert not open_water(tile(dry), model=model).any()
        assert SeaModel.learn([tile(dry)]) is None


@pytest.mark.parametrize("width", [5, 17, 66])
def test_perimeter_gradient_ties_keep_every_sample(width):
    # A linear ramp yields the same nonintegral gradient length across the
    # interior. Border samples have lower energy and remain eligible too.
    y, x = np.indices((21, width))
    gray = (40 + x * 2 + y * 3).astype(np.uint8)
    rim = np.repeat(np.repeat(gray, 6, axis=0), 6, axis=1)
    bgr = np.repeat(rim[:, :, None], 3, axis=2)
    assert _quiet_rim(bgr).shape == (gray.size, 3)


def test_southern_recheck_excludes_dock_contamination():
    deep = tile((46, 81, 57))
    outside = deep.copy()
    outside[:, :68] = (112, 199, 225)
    lower = deep.copy()
    lower[:, 20:43] = (36, 53, 101)
    model = SeaModel.learn([outside], [lower])
    assert model and model.matches(deep).all() and model.radius < 20
    assert SeaModel.learn([]) is None and SeaModel.learn([deep[:5, :5]]) is None


def test_only_verified_dusk_water_can_bridge_the_menu():
    image = tile((46, 81, 57))
    model = SeaModel.northwest(image)
    assert model and not open_water(image).any()
    tab = np.zeros(image.shape[:2], bool)
    tab[20:38, 2:36] = tab[20:38, 156:188] = True
    valid = ~tab
    image[tab] = 0
    image[38, 10:16] = (48, 74, 113)
    image[19, 16:22] = (29, 146, 60)
    before = image.copy()
    filled = _bridge_water(image, valid, tab, model=model)
    assert filled[20:38, 2:10].all() and filled[20:38, 22:36].all()
    assert not filled[:, 10:22].any() and not filled[:, 36:].any()
    np.testing.assert_array_equal(image[~filled], before[~filled])


def test_exposure_and_temperature_are_solved_on_supported_pairs_only():
    a = tile((135, 160, 179))
    b = tile((147, 166, 177))
    c = tile((164, 188, 192))
    tiles = [a, b, c, a.copy()]
    origins = [(0, 0), (82, 0), (82, 38), (1000, 0)]
    pairs = [(0, 1), (1, 2), (0, 2), (2, 3)]
    balance = tile_balance(tiles, origins, pairs, None, None)
    before = np.stack([t[0, 0] for t in tiles])
    after = np.stack([_apply_gain(t, None, balance=f)[0, 0] for t, f in zip(tiles, balance, strict=True)])
    assert np.max(np.ptp(after[:3], axis=0)) < .25 * np.max(np.ptp(before[:3], axis=0))
    assert balance[0, 0] > balance[0, 2] and np.all((balance >= .86) & (balance <= 1.16))
    np.testing.assert_array_equal(balance[3], np.ones(3))
    masked = np.zeros(a.shape[:2], np.uint8)
    np.testing.assert_array_equal(tile_balance(tiles, origins, pairs, masked, None), np.ones((4, 3)))


def test_unsupported_overlaps_and_clipped_colours_cannot_relight_the_scan():
    a = tile((135, 160, 179))
    for other in (a, tile((0, 0, 0)), tile((255, 180, 180)), tile((31, 94, 48))):
        factors = tile_balance([a, other], [(0, 0), (70, 0)], [(0, 1)], None, None)
        np.testing.assert_array_equal(factors, np.ones((2, 3)))


def test_warm_snow_does_not_push_seams_into_the_dark_corner():
    snow = tile((147, 232, 239))
    green = snow.copy()
    green[30:75, 60:99] = (46, 133, 64)
    assert _canopy_mask(snow, False).all()
    assert not _canopy_mask(snow, True).any()
    assert _canopy_mask(green, True)[30:75, 60:99].all()
    assert not _canopy_mask(tile((97, 193, 109)), True).any()
