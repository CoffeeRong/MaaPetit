"""Camera geometry round trips and HUD-safe edges for planar max-zoom scans."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_south import SouthEdge
from maapetit.agent.navigation._scan_relief import ScanRelief
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.scan_alignment import ScanAlignment
from maapetit.agent.navigation.seam_compositor import _align_crossings, _blend_sea


def _terraces():
    beach = np.zeros((80, 96), np.uint8)
    beach[5:75, 5:91] = 1
    beach[10:70, 10:86] = 0
    terrain = np.zeros_like(beach, dtype=np.float32)
    image = np.full((800, 960, 3), (200, 218, 210), np.uint8)
    image[cv2.resize(beach, (960, 800), interpolation=cv2.INTER_NEAREST) > 0] = (128, 210, 230)
    for row in (34, 55):
        for i, (height, offset) in enumerate(((.6, 3), (1.2, 11), (1.8, 19), (2.4, 28))):
            x = 16 + 17*i
            terrain[row-13:row, x:x+12] = height
            top = 10*row - offset
            image[top:top+12, x*10:(x+12)*10] = (55, 83, 60)
    return image, beach > 0, terrain


@pytest.mark.parametrize("cell", [8, 13, 16])
@pytest.mark.parametrize("mirror", [True, False])
def test_high_exposed_cliffs_use_multiple_measured_levels(cell, mirror):
    ground = np.zeros((136, 160), np.float32)
    gray = np.full((len(ground)*cell, 160*cell), 215, np.uint8)
    for n, row in enumerate((29, 37, 52, 60, 73, 118)):
        level = 5.6 if n < 5 else 1.2
        x = 10 + n * 21
        ground[row-5:row, x:x+18] = level
        lip = round((row - 1.2*level) * cell)
        gray[lip:lip+cell, x*cell:(x+18)*cell] = 45
    if mirror:
        ground, gray = np.fliplr(ground).copy(), np.fliplr(gray).copy()
    image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    fit = ScanRelief.measure(image, ground, cell)
    x = (141 if mirror else 19)*cell
    assert fit and fit.project(x, (29 - 1.2*5.6)*cell) == pytest.approx(29*cell, abs=2)
    for y in np.arange(0, 135*cell, cell//2):
        assert fit.project(x, fit.project(x, y), inverse=True) == pytest.approx(y)
    # A run of repeated stripes on a single high surface does not calibrate pitch.
    image[95*cell:] = 215
    assert ScanRelief.measure(image, ground, cell) is None


def test_grass_lips_require_agreement_in_green_and_chroma():
    image, _, terrain = _terraces()
    faces = image[:, :, 1] == 83
    image[:] = (48, 164, 64)
    image[faces] = (48, 104, 182)
    assert np.ptp(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)) <= 1
    fit = ScanRelief.measure(image, terrain, 10)
    assert fit and fit.project(730, 312) == pytest.approx(340, abs=3)
    # No chromatic edge. A green-only response cannot calibrate the scan.
    image[:] = (10, 150, 90)
    image[faces] = (255, 108, 48)
    assert ScanRelief.measure(image, terrain, 10) is None


def test_ground_and_camera_points_share_the_persisted_monotone_surface() -> None:
    image, beach, terrain = _terraces()
    fit = ScanAlignment.fit(image, beach, cell_px=10, terrain=terrain)
    assert fit
    meta = {"scan_alignment": fit.describe()}
    restored = ScanAlignment.restore(meta, 960, 800)
    assert restored
    x, y = restored.to_map(730., 312.)
    assert (x, y) == pytest.approx((730, 340), abs=3)
    assert restored.to_scan((x, y)) == pytest.approx((730, 312))
    rendered = restored.render(image)
    assert rendered[342, 730, 0] < 100 and rendered[312, 730, 0] > 160
    assert restored.restore_scan(rendered)[315, 730, 0] < 100
    for x in (115, 250, 676.5, 728):
        points = [restored.to_map(x, y) for y in range(50, 750, 3)]
        assert all(a[1] < b[1] for a, b in zip(points, points[1:]))
        np.testing.assert_allclose([restored.to_scan(p)[1] for p in points], np.arange(50, 750, 3), atol=.001)
    # Reject a folded or incomplete grid instead of silently changing the coordinate system.
    bad = meta["scan_alignment"]["relief_px"]
    bad[20][12] = bad[19][12] + 10
    assert ScanAlignment.restore(meta, 960, 800) is None
    bad.pop()
    assert ScanAlignment.restore(meta, 960, 800) is None


def test_rising_terrain_preserves_crown_height_and_cliff_location():
    image, beach, terrain = _terraces()
    plain = ScanAlignment.fit(image, beach, cell_px=10, terrain=terrain)
    assert plain
    # The same canopy population on four terraces. The rightmost tree is
    # just above the steepest slope, well north of the measured cliff.
    yy, xx = np.indices(image.shape[:2])
    for x in (220, 390, 560, 730):
        tree = ((xx-x)/15)**2 + ((yy-165)/18)**2 <= 1.
        image[tree] = (55, 155, 58)
        image[tree & (yy < 164)] = (73, 220, 86)
    fit = ScanAlignment.fit(image, beach, cell_px=10, terrain=terrain)
    assert fit
    assert plain.to_map(730, 183)[1] - plain.to_map(730, 147)[1] > 48
    bottom = fit.to_map(730, 183)
    assert bottom == pytest.approx(plain.to_map(730, 183), abs=1)
    assert bottom[1] - fit.to_map(730, 147)[1] == pytest.approx(36., abs=3)
    assert fit.to_map(730, 312) == pytest.approx(plain.to_map(730, 312), abs=1)
    restored = ScanAlignment.restore({"scan_alignment": fit.describe()}, 960, 800)
    assert restored
    assert restored.to_scan(bottom) == pytest.approx((730, 183))
    assert np.array_equal(restored.render(image), fit.render(image))


def test_water_blend_follows_the_valid_corner_without_mixing_land_or_a_hole():
    top = np.full((160, 100, 3), (46, 64, 16), np.uint8)
    bottom = np.full_like(top, (107, 134, 48))
    visible = np.ones(top.shape[:2], dtype=bool)
    visible[:20, 58:] = False
    top[~visible] = 0
    top[130:, 25:75] = (45, 164, 210)  # pier
    mix = np.zeros(top.shape[:2], np.float32)
    mix[:, 50:] = 1.
    before = mix.copy()
    _blend_sea(top, bottom, visible, np.ones_like(visible), mix)
    assert np.allclose(mix[130:, 25:75], before[130:, 25:75])
    assert np.all(mix[10, 55:58] > .95)
    assert mix[48, 50] > mix[90, 50]  # the notch still influences this point
    assert .45 < mix[90, 50] < .55
    assert np.max(np.abs(np.diff(mix[90]))) < .03


def test_height_alone_never_justifies_warping_a_flat_image() -> None:
    image, beach, terrain = _terraces()
    image[image[:, :, 0] == 55] = (200, 218, 210)
    for grid in (terrain, terrain[:-1], np.full_like(terrain, np.nan)):
        fit = ScanAlignment.fit(image, beach, cell_px=10, terrain=grid)
        assert fit and fit.describe()["method"] == "beach_affine_v1"
        assert fit.to_map(730., 312.) == pytest.approx((730., 312.), abs=2)


def test_relief_changes_positions_without_rotating_the_heading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    image, beach, terrain = _terraces()
    fit = ScanAlignment.fit(image, beach, cell_px=10, terrain=terrain)
    assert fit
    meta = {"scan_alignment": fit.describe(), "viewport_roi": [0, 0, 960, 800], "scale": 1.}
    cache, _ = IslandPanoramaCache.from_memory(fit.render(image), meta, cache_dir=tmp_path)
    monkeypatch.setattr(cache, "match_frame_transform", lambda *a, **kw: (True, np.eye(2, 3), .9))
    result = cache.match_landmarks(
        image, [(730, 312), (740, 322), (740, 322)], None,
        min_conf=.5, player_mask_fn=lambda _: None, hint_xy=None, has_heading=True,
    )
    assert result
    (foot, tip, candidate), _ = result
    assert foot == pytest.approx(fit.surface(730, 312))
    assert np.subtract(tip, foot) == pytest.approx((10, 10))
    assert candidate == pytest.approx(fit.surface(740, 322))
    assert abs(candidate[1] - tip[1]) > 1
    delta, _ = cache.reprobe_geometry(candidate, (foot[0]-480, foot[1]-400))
    assert delta == pytest.approx((10, 10), abs=.1)


def test_south_extension_recovers_pier_and_excludes_hud_and_black_corner() -> None:
    edge = SouthEdge((90, 72, 1120, 398), 1.)
    sea = (180, 115, 70)
    upper = np.full((950, 1920, 3), sea, np.uint8)
    left = np.full((720, 1280, 3), sea, np.uint8)
    right = left.copy()
    left[500:562, :485] = (0, 0, 255)  # HUD
    left[520:557, 615:740] = (30, 185, 220)  # pier
    right[458:470, 1190:1210] = 0  # final tile ends above the last row
    edge.observe(0, 1, left)
    edge.observe(1, 1, right)
    # Insufficient overlap would leave the right tile's HUD on unobserved land.
    crop = (0, 0, 1920, 950)
    origins = [(0, 562), (800, 562), (400, 562)]
    partial, _, _ = edge.extend(upper, origins, np.eye(3), crop)
    assert len(partial) < 1000
    edge.observe(2, 1, np.full_like(left, sea))
    edge.observe(3, 0, left)
    image, trim, ocean = edge.extend(upper, origins, np.eye(3), crop)
    assert len(image) >= 1050 and ocean > 0
    assert np.all(image[1025, 550-trim] == (30, 185, 220))
    assert image[:, :, 2].max() < 255 and image.max(axis=2).min() > 6
    assert image.shape[1] < upper.shape[1]


def test_local_fence_correction_keeps_nonoverlapping_pixels_unchanged() -> None:
    a = np.zeros((352, 160, 3), np.uint8)
    a[[54, 97, 150, 178, 240, 288]] = 210
    b = np.roll(a, 6, axis=0)
    cover = np.ones(a.shape[:2], np.uint8)
    cover[:, :13] = 0
    left, right = a.copy(), b.copy()
    _align_crossings(a, b, cover)
    assert cv2.absdiff(a[:, 40:120], b[:, 40:120]).sum() < cv2.absdiff(left[:, 40:120], right[:, 40:120]).sum() * .1
    assert np.array_equal(a[:, :13], left[:, :13]) and np.array_equal(b[:, :13], right[:, :13])
    assert np.array_equal(a[:, 0], left[:, 0]) and np.array_equal(b[:, -1], right[:, -1])
