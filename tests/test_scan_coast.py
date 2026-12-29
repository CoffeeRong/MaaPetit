"""Synthetic coastal geometry for the maximum-zoom registration gate."""
from dataclasses import replace

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._scan_coast import fit_coast
from maapetit.agent.navigation.island_cache import default_overrides
from maapetit.agent.navigation.map_objects import MapObjectResult
from maapetit.agent.navigation.scan_registration import register_scan, ScanRegistrationError


def _island():
    beach = np.zeros((96, 104), bool)
    beach[8:75, 9:95] = True
    beach[15:69, 15:89] = False
    ground = np.full(beach.shape, np.nan, np.float32)
    ground[beach] = 0.
    ground[15:69, 15:89] = 1.
    ground[75:87, 22:36] = .6
    image = np.full((*beach.shape, 3), (46, 81, 57), np.uint8)
    image[ground == 1] = (148, 235, 243)
    image[ground == .6] = (56, 91, 152)
    image[beach] = (75, 173, 232)
    return cv2.resize(image, None, fx=8., fy=8., interpolation=cv2.INTER_NEAREST), beach, ground


def test_adaptive_sand_separates_snow_and_verifies_the_whole_dock():
    image, beach, terrain = _island()
    result = fit_coast(image, beach, terrain)
    assert result and result.beach_iou > .94
    assert result.diagnostics["anchor"] == "beach"
    assert result.diagnostics["sand_min"] > 100
    for key in ("land_iou", "dock_cover", "dock_flanks", "dock_beyond"):
        assert result.diagnostics[key] >= .95


@pytest.mark.parametrize("mirror", [False, True])
def test_sunlit_water_beside_the_dock_still_requires_a_visible_end_and_both_flanks(mirror):
    image, beach, terrain = _island()
    deep = (154, 159, 61)
    image[image[:, :, 0] == 46] = deep
    # A shelf off one side of the pier changes gradually from green to blue.
    image[75*8:, 36*8:56*8] = np.linspace((65, 149, 65), deep, 20*8)
    if mirror:
        image, beach, terrain = (np.fliplr(x).copy() for x in (image, beach, terrain))
    fit = fit_coast(image, beach, terrain)
    assert fit and fit.diagnostics["dock_flanks"] > .8
    assert fit_coast(image[:85*8], beach, terrain) is None
    blocked = image.copy()
    side = slice(-44*8, -36*8) if mirror else slice(36*8, 44*8)
    blocked[75*8:, side] = (42, 143, 72)
    messages = []
    scan = register_scan(blocked, MapObjectResult(), beach, overrides=default_overrides(),
                         terrain=terrain, log_fn=messages.append)
    assert scan is None
    assert any("较弱一侧海水" in message for message in messages)


def test_pale_sand_and_yellow_deck_are_separate_observations():
    _, beach, terrain = _island()
    hsv = np.full((*beach.shape, 3), (108, 200, 132), np.uint8)
    hsv[terrain == 1] = (20, 19, 249)
    hsv[beach] = (21, 77, 247)
    hsv[beach & (np.indices(beach.shape)[1] < 24)] = (21, 61, 248)
    # A narrow walkway joins the deck to the sand. Its hue is also yellow,
    # but the deck is much more saturated than the surrounding beach.
    hsv[terrain == .6] = (21, 143, 228)
    image = cv2.resize(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), None, fx=8., fy=8., interpolation=cv2.INTER_NEAREST)
    result = fit_coast(image, beach, terrain)
    assert result and result.beach_iou > .94
    assert result.diagnostics["sand_min"] <= 61 < result.diagnostics["sand_max"] < 143
    assert result.diagnostics["dock_cover"] >= .95
    assert fit_coast(image[:85*8], beach, terrain) is None


def test_broken_beach_requires_the_silhouette_and_an_independent_dock():
    image, beach, terrain = _island()
    # Two breaks remove any single large matching beach component.
    image[39*8:43*8, 9*8:95*8] = (148, 235, 243)
    assert fit_coast(image, beach, None) is None
    result = fit_coast(image, beach, terrain)
    assert result and result.diagnostics["anchor"] == "south_dock" and result.beach_iou > .8
    assert fit_coast(image, beach, np.fliplr(terrain)) is None
    image[8*8:60*8, 9*8:95*8] = (148, 235, 243)
    assert fit_coast(image, beach, terrain) is None


@pytest.mark.parametrize("damage", ["cut", "missing", "padding", "blocked", "wrong"])
def test_sand_alone_cannot_authorize_navigation(damage):
    image, beach, terrain = _island()
    if damage == "cut":
        image = image[:85*8]
    elif damage == "missing":
        image[75*8:] = (46, 81, 57)
    elif damage == "padding":
        image[87*8:] = 0
    elif damage == "blocked":
        image[75*8:87*8, 36*8:42*8] = (164, 231, 240)
    else:
        terrain = np.roll(terrain, 34, axis=1)
    assert fit_coast(image, beach, terrain) is None


def test_display_crop_checks_centres_even_after_the_beach_matches():
    image, beach, terrain = _island()
    scan = register_scan(image, MapObjectResult(), beach, overrides=default_overrides(), terrain=terrain)
    assert scan is not None
    tidal = np.zeros_like(beach)
    tidal[90, 19:24] = True
    assert scan.check_coastal_cells(beach, tidal) == 5
    clipped = scan.valid.copy()
    clipped[90 * scan.alignment.cell_px:] = False
    partial = replace(scan, valid=clipped)
    assert partial.shoreline_coverage(beach) == 1.
    with pytest.raises(ScanRegistrationError, match="CoastClipped"):
        partial.check_coastal_cells(beach, tidal)
    clipped[:10 * scan.alignment.cell_px] = False
    with pytest.raises(ScanRegistrationError, match="CoastClipped"):
        partial.check_coastal_cells(beach, None)
