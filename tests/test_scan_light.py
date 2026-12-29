"""Colour and exposure regressions use synthetic tiles without player data."""
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_south import SouthEdge, _bridge_water
from maapetit.agent.navigation._panorama_sweep import border_land_ratio, cropped_border_ratios
from maapetit.agent.navigation._panorama_water import SeaModel, _quiet_rim, open_water
from maapetit.agent.navigation._scan_exposure import tile_balance
from maapetit.agent.navigation.seam_compositor import _apply_gain, _canopy_mask


def tile(bgr):
    return np.full((108, 192, 3), bgr, np.uint8)


def test_shelf_can_extend_measured_sea_only_on_the_finished_scan():
    deep = (154, 159, 61)
    model = SeaModel.northwest(tile(deep))
    assert model is not None
    coast = tile((65, 149, 65))
    coast[:, :80] = np.linspace(deep, coast[0, -1], 80)
    assert not open_water(coast, model=model, continuous_shore=True)[:, -60:].any()
    assert cropped_border_ratios(coast, 2, 4, 1.)["bottom"] == 1.
    assert border_land_ratio(coast, "right", model=model) == 1.
    assert cropped_border_ratios(coast, 2, 4, 1., model=model)["bottom"] == 0.
    assert model.connected_shallows(coast).all()


def test_reflections_need_a_broad_path_to_the_rim_and_never_confirm_a_swipe_stop():
    deep, olive = (52, 91, 66), (56, 126, 129)
    model = SeaModel.northwest(tile(deep))
    assert model is not None
    coast = tile(olive)
    coast[:, :90] = np.linspace(deep, olive, 90)
    assert model.coastal_ambiguity(coast)[:, -60:].all()
    assert not model.connected_shallows(coast)[:, -60:].any()
    assert not open_water(coast, model=model, continuous_shore=True)[:, -60:].any()
    assert border_land_ratio(coast, "right", model=model) == 1.
    for barrier in ((0, 0, 0), (229, 232, 235), (75, 173, 232)):
        blocked = coast.copy()
        blocked[:, 92:104] = barrier
        blocked[50:53] = coast[50:53]
        assert not model.coastal_ambiguity(blocked)[:, -60:].any()


@pytest.mark.parametrize("barrier", ["bank", "step", "bridge", "padding", "inland"])
def test_green_patch_needs_a_smooth_broad_path_to_the_outer_sea(barrier):
    deep = (154, 159, 61)
    model = SeaModel.northwest(tile(deep))
    assert model is not None
    patch = tile((65, 149, 65))
    patch[:, :80] = np.linspace(deep, patch[0, -1], 80)
    if barrier == "inland":
        # A blue pond with a shallow margin is cut off from the frame.
        patch[:12] = patch[-12:] = patch[:, :12] = (57, 167, 214)
    elif barrier == "step":
        patch[:, :80] = deep
    else:
        strip = patch[:, 48:60]
        strip[:51] = strip[56:] = (0, 0, 0) if barrier == "padding" else (42, 143, 72)
        if barrier != "bridge":
            strip[51:56] = strip[0]
    assert not model.connected_shallows(patch)[:, -60:].any()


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


@pytest.mark.parametrize("fault", [None, "no-model", "pier", "hole", "unbounded", "exposure", "wide"])
def test_night_water_reflection_needs_contiguous_support_on_both_sides(fault):
    # The menu hides the water between two visible strips. A reflection
    # brightens just one bank while the other bank stays in shadow.
    image = tile((126, 77, 14))
    image[:20] = (156, 83, 16)
    image[19, 17:22, 0] = [172, 175, 178, 179, 171]
    tab = np.zeros(image.shape[:2], bool)
    tab[20:85, 2:38] = True
    valid = ~tab
    image[tab] = 0
    model = SeaModel((89., 129., 92.), 29.9)
    if fault == "no-model":
        model = None
    elif fault == "pier":
        image[85, 19] = (62, 164, 216)
    elif fault == "hole":
        tab[47, 19] = False
    elif fault == "unbounded":
        image[19, 2:17, 0] = 173
    elif fault == "exposure":
        image[19, 16] = (130, 78, 13)
    elif fault == "wide":
        image[19, 6:34, 0] = 173
    before = image.copy()
    filled = _bridge_water(image, valid, tab, model=model)
    if fault is None:
        assert filled[tab].all() and valid.all()
        assert (image[20:85, 17:22, 0] >= 126).all()
    else:
        assert not filled[:, 17:22].any()
    assert not filled[~tab].any()
    np.testing.assert_array_equal(image[~filled], before[~filled])


@pytest.mark.parametrize("radius", [26.8, 29.9])
@pytest.mark.parametrize("obstructed", [False, True])
def test_western_tab_reflection_does_not_crop_the_recorded_pier(obstructed, radius):
    edge = SouthEdge((90, 72, 1120, 398), 1.)
    model = SeaModel((90., 129., 92.), radius)
    sea = (156, 83, 16)
    deck = (55, 171, 225)
    image = np.full((950, 1700, 3), sea, np.uint8)
    view = np.full((720, 1280, 3), sea, np.uint8)
    view[566:] = (126, 77, 14)
    view[500:562, :485] = (0, 0, 255)
    edge.observe(1, 1, view)
    view[492, 360:365] = (179, 84, 14)
    view[492, 362] = (179, 82, 14)  # outside the tighter Lab fit for exported strips
    view[495:540, 595:650] = deck
    if obstructed:
        view[566, 362] = deck
    edge.observe(0, 1, view)
    out, inset, _ = edge.extend(image, [(0, 552), (580, 552)], np.eye(3), (0, 0, 1700, 950), model=model)
    if obstructed:
        assert len(out) < 1000
    else:
        assert len(out) >= 1050
        np.testing.assert_array_equal(out[1000, 530-inset], deck)
        np.testing.assert_array_equal(out[1049, 530-inset], (126, 77, 14))
        assert out[:, :, 2].max() < 255 and out.max(axis=2).min() > 6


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
