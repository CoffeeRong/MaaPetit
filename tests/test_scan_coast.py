"""Synthetic coastal geometry for the maximum-zoom registration gate."""
from dataclasses import replace
import math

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


@pytest.mark.parametrize("axis", [0, 1])
@pytest.mark.parametrize("direction", [-1, 1])
def test_displaced_strip_cannot_borrow_the_rest_of_the_shoreline(axis, direction):
    image, beach, terrain = _island()
    # A sweep can miss one row/column transition without invalidating most
    # of the beach or the dock. Both opposite shores move at the same seam.
    strip = image[:image.shape[0]//4] if axis == 0 else image[:, :image.shape[1]//5]
    strip[:] = np.roll(strip, direction*32, axis=1-axis)
    assert fit_coast(image, beach, terrain) is None


def test_pier_and_corner_rounding_do_not_count_as_opposite_shore_steps():
    from maapetit.agent.navigation._scan_coast import _shifted_strip

    base = np.zeros((300, 360), np.uint8)
    base[25:245, 30:336] = 1
    base[245:278, 80:115] = 1
    base[15:25, 45:315] = 1
    measured = base.copy()
    measured[245:278] = np.roll(measured[245:278], 9, axis=1)
    measured[15:25] = np.roll(measured[15:25], -9, axis=1)
    assert not _shifted_strip(measured, base)


def _reflected_sea(*, mirror: bool, transition: float):
    image, beach, terrain = _island()
    # Successive rows were captured as the light changed. At the northern
    # edge the sea and beach share the same hue and saturation range.
    rows = np.arange(len(image)) / len(image)
    weight = np.clip((rows - transition) * 5., 0., 1.)[:, None]
    gradient = (1. - weight) * (56, 126, 129) + weight * (52, 91, 66)
    sea = image[:, :, 0] == 46
    image[sea] = gradient[np.nonzero(sea)[0]]
    if mirror:
        return np.fliplr(image).copy(), np.fliplr(beach).copy(), np.fliplr(terrain).copy()
    return image, beach, terrain


@pytest.mark.parametrize(("mirror", "transition"), [(False, .1), (True, .38)])
def test_reflection_recovery_uses_observed_water_and_grid_on_either_shore(mirror, transition):
    image, beach, terrain = _reflected_sea(mirror=mirror, transition=transition)
    scan = register_scan(image, MapObjectResult(), beach, terrain=terrain, overrides=default_overrides())
    assert scan is not None
    coast = scan.alignment.describe()["coast"]
    assert coast["ambiguous_land_fraction"] > 0.
    assert coast["dock_flanks"] > .9 and coast["dock_beyond"] > .9
    assert scan.shoreline_coverage(beach) == 1.
    assert fit_coast(image, beach, np.fliplr(terrain)) is None


@pytest.mark.parametrize("damage", ["blocked", "missing", "padding", "cut", "no_sand"])
def test_reflections_cannot_replace_observed_pier_support_or_sand(damage):
    image, beach, terrain = _reflected_sea(mirror=False, transition=.2)
    if damage == "blocked":
        image[75*8:87*8, 36*8:44*8] = (56, 126, 129)
    elif damage == "missing":
        image[75*8:] = (52, 91, 66)
    elif damage == "padding":
        image[87*8:] = 0
    elif damage == "cut":
        image = image[:85*8]
    else:
        image[image[:, :, 0] == 75] = (148, 235, 243)
    assert fit_coast(image, beach, terrain) is None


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


@pytest.mark.parametrize("mirror", [True, False])
@pytest.mark.parametrize("damage", ["none", "no_gap", "blank", "sand", "grass", "cut_tip"])
def test_pier_shadow_needs_measured_water_on_the_same_flank(mirror, damage):
    image, beach, terrain = _island()
    image[image[:, :, 0] == 46] = (100, 97, 57)
    shadow = (32, 86, 54)
    # Two cells of projected shade, followed by two cells of visible sea.
    image[75*8:87*8, 36*8:38*8] = {
        "blank": (0, 0, 0), "sand": (78, 167, 213), "grass": (45, 146, 72),
    }.get(damage, shadow)
    if damage == "no_gap":
        image[75*8:87*8, 38*8:44*8] = shadow
    if damage == "cut_tip":
        image[87*8:] = 0
    if mirror:
        image, beach, terrain = (np.fliplr(x).copy() for x in (image, beach, terrain))
    fit = fit_coast(image, beach, terrain)
    if damage == "none":
        assert fit and fit.diagnostics["dock_flanks"] >= .8
        assert fit.diagnostics["shadow_samples"] > 0
    else:
        assert fit is None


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


def _sunlit_shore(axis, reverse, light, damage=None):
    _, beach, terrain = _island()
    yy, xx = np.indices(beach.shape)
    phase = (xx / (beach.shape[1] - 1), yy / (beach.shape[0] - 1))[axis]
    if reverse:
        phase = 1 - phase
    # A view can span warm reflected light and cool snow in the same exposure.
    hsv = np.full((*beach.shape, 3), (96, 185, 171), np.uint8)
    snow = (19, 12, 249)
    hsv[terrain == 1] = snow
    hsv[terrain == .6] = (23, 147, 220)
    sand = np.stack((9 + 16 * phase, light + 16 * phase, 255 - 15 * phase), axis=2)
    hsv[beach] = sand[beach]
    if damage == "missing_side":
        hsv[beach & (phase < .48)] = snow
    elif damage == "snow":
        hsv[beach] = snow
    elif damage == "one_color":
        hsv[beach | (terrain == 1)] = (19, 59, 240)
    elif damage == "water":
        hsv[beach] = (94, 73, 231)
    elif damage == "missing_dock":
        hsv[terrain == .6] = hsv[0, 0]
    elif damage == "wrong_dock":
        terrain = np.fliplr(terrain)
    elif damage == "occluded":
        hsv[75:87, 36:44] = (14, 63, 242)
    elif damage == "no_sea":
        hsv[87:] = 0
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), beach, terrain


@pytest.mark.parametrize("axis", [0, 1])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("light, scale", [(36, 5), (46, 8), (59, 11)])
def test_sand_geometry_is_independent_of_the_lighting_gradient(axis, reverse, light, scale):
    raw, beach, terrain = _sunlit_shore(axis, reverse, light)
    image = cv2.resize(raw, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    original = image.copy()
    fit = fit_coast(image, beach, terrain)
    assert fit and fit.beach_iou > .90
    assert fit.diagnostics["dock_flanks"] > .9 and fit.diagnostics["dock_beyond"] > .9
    np.testing.assert_allclose(fit.matrix, np.eye(2, 3), atol=.35)
    np.testing.assert_array_equal(image, original)


@pytest.mark.parametrize("damage", [
    "missing_side", "snow", "one_color", "water", "missing_dock", "wrong_dock", "occluded", "no_sea",
])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_matching_outline_alone_cannot_explain_a_sunlit_shore(damage, reverse):
    raw, beach, terrain = _sunlit_shore(0, reverse, 46, damage)
    image = cv2.resize(raw, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST)
    assert fit_coast(image, beach, terrain) is None


@pytest.mark.parametrize("rated", [True, False])
@pytest.mark.parametrize("shift", [0, 4, -5])
@pytest.mark.parametrize("unit", [16, 32])
@pytest.mark.parametrize("camera_px", [8, 16])
def test_registered_grid_checks_independent_areas_and_preserves_world_marks(unit, shift, camera_px, rated):
    from maapetit.agent.navigation.flat_map import ChunkGrid

    image, beach, terrain = _island()
    beach = np.pad(beach, ((0, 0), (0, 8)))
    terrain = np.pad(terrain, ((0, 0), (0, 8)), constant_values=np.nan)
    image = cv2.copyMakeBorder(image, 0, 0, 0, 64, cv2.BORDER_REPLICATE)
    # Grain inside the ground identifies the area independently of its perimeter.
    rng = np.random.default_rng(172)
    value = rng.integers(125, 230, beach.shape, dtype=np.uint8)
    ground = cv2.resize(value, None, fx=8, fy=8, interpolation=cv2.INTER_LINEAR)
    interior = np.repeat(np.repeat(terrain == 1, 8, axis=0), 8, axis=1)
    image[interior] = ground[interior, None]
    old = image.copy()
    old[interior] = np.roll(ground, shift * 8, axis=1)[interior, None]
    previous = cv2.resize(old, None, fx=unit / 8, fy=unit / 8)
    image = cv2.resize(image, None, fx=camera_px / 8, fy=camera_px / 8)
    cg = ChunkGrid(tuple(range(0, 897, 128)), tuple(range(0, 769, 128)), 128., 128.)
    world = dict(width=112, height=96, gx_min=-24, gz_min=80, meters_per_cell=.6)
    cache = dict(uid="test", scene=2, map_id=7, snapshot="d" * 24, snapshot_version=2)
    old_meta = dict(flat_rectified=True, stitch_mode="flat_wasd_rows", tile_px=unit,
                    chunk_grid={**cg.to_dict(), "world_score": .84}, world_grid=world, game_cache=cache)
    if not rated:
        del old_meta["chunk_grid"]["world_score"]
    marks = dict(revision=2, nav_blocks=[[unit * 7, unit * 9, unit, unit]],
                 map_pins=[dict(name="a", x=16.25 * unit, y=53.5 * unit)])
    options = dict(previous=previous, previous_meta=old_meta, terrain=terrain,
                   current_meta=dict(world_grid=world, game_cache=cache), overrides=marks)
    if shift:
        with pytest.raises(ScanRegistrationError, match="GridAlignmentConflict"):
            register_scan(image, MapObjectResult(), beach, **options)
    else:
        registered = register_scan(image, MapObjectResult(), beach, **options)
        assert registered and registered.alignment.describe()["coast"]["grid_samples"] >= 6
        assert registered.alignment.cell_px == camera_px
        assert registered.overrides["nav_blocks"] == [[7 * camera_px, 9 * camera_px, camera_px, camera_px]]
        assert registered.overrides["map_pins"] == [dict(name="a", x=16.25 * camera_px, y=53.5 * camera_px)]
        assert registered.overrides["revision"] == 2 + (unit != camera_px)
    assert marks["revision"] == 2 and marks["map_pins"][0]["x"] == 16.25 * unit
    if not rated and not shift:
        with pytest.raises(ScanRegistrationError, match="GridAlignmentUnavailable"):
            register_scan(image, MapObjectResult(), beach, **{**options, "previous": np.zeros_like(previous)})
        old_meta["game_cache"] = dict(cache, snapshot="e" * 24)
        with pytest.raises(ScanRegistrationError, match="WorldGridChanged"):
            register_scan(image, MapObjectResult(), beach, **options)
        assert marks["map_pins"][0]["x"] == 16.25 * unit


@pytest.mark.parametrize("change", [
    "owner", "scene", "map", "origin", "spacing", "lines", "stale", "blank",
    "weak", "infinite", "boolean", "unrated", "stamp",
])
def test_only_the_same_island_can_supply_grid_evidence(change):
    from maapetit.agent.navigation.flat_map import ChunkGrid

    image, beach, terrain = _island()
    beach = np.pad(beach, ((0, 0), (0, 8)))
    terrain = np.pad(terrain, ((0, 0), (0, 8)), constant_values=np.nan)
    image = cv2.copyMakeBorder(image, 0, 0, 0, 64, cv2.BORDER_REPLICATE)
    grid = ChunkGrid(tuple(range(0, 897, 128)), tuple(range(0, 769, 128)), 128., 128.)
    world = dict(width=112, height=96, gx_min=0, gz_min=0, meters_per_cell=.6)
    cache = dict(uid="me", scene=2, map_id=5, snapshot="1" * 24, snapshot_version=2)
    old = dict(flat_rectified=True, stitch_mode="flat_wasd_rows", tile_px=8,
               chunk_grid={**grid.to_dict(), "world_score": .92}, world_grid=world.copy(), game_cache=cache.copy())
    previous = image.copy()
    if change in ("owner", "scene", "map"):
        old["game_cache"][{"owner": "uid", "scene": "scene", "map": "map_id"}[change]] = "other"
    elif change in ("origin", "spacing"):
        old["world_grid"]["gx_min" if change == "origin" else "meters_per_cell"] = 1
    elif change == "lines":
        old["chunk_grid"]["y_lines"][1] = -32
    elif change == "stale":
        old["game_cache"]["snapshot"] = "b" * 24
    elif change in ("weak", "infinite", "boolean", "unrated"):
        old["chunk_grid"]["world_score"] = {
            "weak": .25, "infinite": math.inf, "boolean": True, "unrated": None,
        }[change]
    elif change == "stamp":
        cache["snapshot"] = old["game_cache"]["snapshot"] = "z" * 24
    else:
        previous[:] = 125
    args = dict(previous=previous, previous_meta=old, current_meta=dict(world_grid=world, game_cache=cache),
                terrain=terrain, overrides=default_overrides())
    if change == "stale":
        # A new snapshot gets its own island. A retry at the old target must
        # fail even when there are no pins and both shorelines happen to fit.
        with pytest.raises(ScanRegistrationError, match="WorldGridChanged"):
            register_scan(image, MapObjectResult(), beach, **args)
        args.update(previous=None, previous_meta=None)
    if change in ("stale", "blank"):
        fit = register_scan(image, MapObjectResult(), beach, **args)
        assert fit and not fit.alignment.describe()["coast"].get("grid_samples")
    else:
        with pytest.raises(ScanRegistrationError, match="WorldGridChanged"):
            register_scan(image, MapObjectResult(), beach, **args)


@pytest.mark.parametrize("unit", [8, 16, 32])
def test_transfer_between_grid_and_camera_projects_only_visible_crowns(monkeypatch, unit):
    from maapetit.agent.navigation._scan_relief import ScanRelief
    from maapetit.agent.navigation.flat_map import ChunkGrid
    from maapetit.agent.navigation.map_objects import TreeObject

    raw, beach, heights = _island()
    beach = np.pad(beach, ((0, 0), (0, 8)))
    heights = np.pad(heights, ((0, 0), (0, 8)), constant_values=np.nan)
    image = cv2.copyMakeBorder(raw, 0, 0, 0, 64, cv2.BORDER_REPLICATE)
    old = cv2.resize(image, (112*unit, 96*unit))
    grid = ChunkGrid(tuple(range(0, 897, 128)), tuple(range(0, 769, 128)), 128., 128.)
    cache = dict(uid="map", scene=2, map_id=3, snapshot="a"*24, snapshot_version=2)
    world = dict(width=112, height=96, gx_min=0, gz_min=0, meters_per_cell=.6)
    meta = dict(flat_rectified=True, stitch_mode="flat_wasd_rows", tile_px=unit, world_grid=world,
                chunk_grid={**grid.to_dict(), "world_score": .95}, game_cache=cache)
    offsets = np.zeros((97, 113), np.int16)
    offsets[1:-1] = 5
    monkeypatch.setattr(ScanRelief, "measure", lambda plane, terrain, cell: ScanRelief(offsets, cell))
    crown = TreeObject("oak", 50*unit, 35*unit, 48*unit, 39*unit, "plain", False, .9, 0.,
                       (49*unit, 34*unit, 2*unit, 2*unit), trunk=(50*unit, 38*unit))
    marks = dict(default_overrides(), map_pins=[dict(name="origin", x=50*unit, y=35*unit)])
    result = register_scan(image, MapObjectResult(), beach, previous=old, previous_meta=meta,
                           old_objects=MapObjectResult(trees=[crown]), current_meta=meta,
                           terrain=heights, overrides=marks)
    assert result and result.old_objects
    tree, = result.old_objects.trees
    assert result.alignment.cell_px == 8
    assert (tree.x, tree.y) == (400., 285.)
    assert tree.bbox[:2] == (392, 277)
    assert tree.trunk == (400., 304.)
    assert (tree.approach_x, tree.approach_y) == (384., 312.)
    assert result.overrides["map_pins"] == [dict(name="origin", x=400., y=280.)]
    assert crown.y == 35*unit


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


@pytest.mark.parametrize("failure", [None, "ShorelineClipped", "CoastClipped", "WorldGridChanged"])
def test_replay_and_publication_share_one_coast_contract(failure):
    from maapetit.agent.navigation.scan_alignment import ScanAlignment
    from maapetit.agent.navigation.scan_registration import RegisteredScan

    image = np.full((80, 96, 3), 127, np.uint8)
    valid = np.ones(image.shape[:2], bool)
    beach = np.zeros((10, 12), bool)
    beach[2, 3] = True
    tidal = np.zeros_like(beach)
    tidal[7, 6:9] = True
    bounds = (0, 0, 96, 56 if failure == "CoastClipped" else 80)
    if failure == "ShorelineClipped":
        valid[16:24, 24:32] = False
    if failure == "WorldGridChanged":
        beach = beach[:-1]
    fit = ScanAlignment(np.eye(2, 3), (96, 80), (96, 80), .93, 8)
    scan = RegisteredScan(image, MapObjectResult(), valid, None, {}, fit, bounds)
    if failure:
        with pytest.raises(ScanRegistrationError, match=failure):
            scan.verified_geometry(beach, tidal)
    else:
        assert scan.verified_geometry(beach, tidal) == dict(
            fit.describe(), display_bounds=list(bounds), beach_coverage=1., tidal_cells=3,
        )


@pytest.mark.parametrize("fault", ["clear", "dry", "unknown", "side", "shifted", "inland", "shore", "empty"])
def test_raw_tide_recovery_keeps_display_and_validity_in_lockstep(fault):
    from maapetit.agent.navigation.scan_alignment import ScanAlignment
    from maapetit.agent.navigation.scan_registration import RegisteredScan

    h, w, cell = 80, 104, 8
    image = np.full((h, w, 3), (158, 83, 18), np.uint8)
    image[64:] = 0
    water = np.full((16, w, 3), (152, 84, 18), np.uint8)
    shore = np.zeros((h // cell, w // cell), bool)
    shore[4, 7] = True
    tidal = np.zeros_like(shore)
    tidal[8, 5:8] = True
    if fault == "side":
        image[:, :8] = 0
        tidal[5, 0] = True
    if fault == "dry":
        water[4, 44] = (115, 155, 170)
    if fault == "unknown":
        water[4, 44] = 0
    if fault == "shifted":
        water = water[:, 1:]
    if fault == "inland":
        image[20:36, 20:36] = 0
        tidal[3, 3] = True
    if fault == "shore":
        shore[8, 6] = True
    if fault == "empty":
        water[:] = 0
    original = image.copy()
    fit = ScanAlignment(np.eye(2, 3), (w, 64), (w, h), 1., cell)
    scan = RegisteredScan(image, MapObjectResult(), image.max(axis=2) > 6, None, {}, fit)
    if fault == "clear":
        fixed = scan.with_tidal_water(shore, tidal, water)
        assert fixed.check_coastal_cells(shore, tidal) == 3
        assert fixed.display_bounds is not None
        x, y, dx, dy = fixed.display_bounds
        assert x <= 44 < x + dx and y <= 68 < y + dy
        np.testing.assert_array_equal(fixed.image[68, 44], water[4, 44])
        np.testing.assert_array_equal(fixed.image[:64], original[:64])
    else:
        with pytest.raises(ScanRegistrationError, match="CoastClipped"):
            scan.with_tidal_water(shore, tidal, water).check_coastal_cells(shore, tidal)
    np.testing.assert_array_equal(image, original)
