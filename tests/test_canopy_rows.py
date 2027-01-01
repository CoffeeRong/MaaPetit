"""Thin, touching rows never establish global scale or imply missing trees."""
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from maapetit.agent.action._island_photo import save_photo
from maapetit.agent.navigation._scan_crowns import detect_scan_crowns
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector
from maapetit.agent.navigation.map_panorama import StitchedPanorama


@pytest.mark.parametrize("size", [17, 22, 26])
@pytest.mark.parametrize("count", [2, 3, 6])
def test_length_alone_does_not_split_a_wall_into_trees(size, count):
    from maapetit.agent.navigation.map_objects import _try_split_cluster

    fence = np.ones((size*count, size), dtype=bool)
    for stripe in (fence, fence.T):
        assert not _try_split_cluster(stripe, size)


@pytest.mark.parametrize("r", [8, 10, 13])
def test_measured_waist_not_the_crop_edge_separates_two_crowns(r):
    from maapetit.agent.navigation.map_objects import _try_split_cluster

    for end in (2*r, 3*r):
        # A tight crop has no exterior zeros. Distances still have to be
        # measured to all four sides, including the edge of the crop.
        group = np.ones((end+2*r, 2*r), bool)
        group[end-2:end+2, :r//2] = False
        group[end-2:end+2, -r//2:] = False
        for x, flip in ((group, False), (group.T, True)):
            parts = _try_split_cluster(x, 2*r)
            assert len(parts) == 2
            centers = sorted(np.mean(np.nonzero(p)[int(flip)]) for p in parts)
            assert centers[0] < end-r/2 and centers[1] > end+r/2


@pytest.mark.parametrize("cast", [(0, 0, 0), (54, 11, 0), (4, 0, 56)])
def test_color_correction_preserves_every_channel_value_and_the_unmodified_source(cast):
    from maapetit.agent.navigation.map_objects import _normalize_map_white_balance

    img = np.broadcast_to(np.array([245-c for c in cast], np.uint8), (120, 256, 3)).copy()
    img[:12] = np.arange(256, dtype=np.uint8)[None, :, None]
    mask = np.ones(img.shape[:2], bool)
    mask[:12] = False
    original = img.copy()
    gains = np.clip(np.mean(img[20, 0])/img[20, 0], .80, 1.35)
    normalized, _ = _normalize_map_white_balance(img, mask)
    np.testing.assert_array_equal(normalized, np.minimum(255., img.astype(np.float32)*gains.astype(np.float32)).astype(np.uint8))
    np.testing.assert_array_equal(img, original)


def _row(r, n, pine, *, contrast=1., control="", flip=False):
    w = (2*n+9)*r
    image = np.full((12*r, w, 3), (198, 235, 250), np.uint8)
    targets = []
    for k in range(n):
        if k == n//2:
            continue
        x, y = (5+2*k)*r, 5*r
        targets.append(x)
        if control != "floating":
            cv2.rectangle(image, (x-r*2//3, y+r//2), (x+r*2//3, y+2*r), (16, 42, 97), -1)
        if pine:
            for delta, color in [(r, (19, 60, 47)), (r//2, (23, 104, 54)), (0, (40, 176, 67))]:
                cv2.circle(image, (x, y+delta), r, color, -1)
            cv2.ellipse(image, (x-r//4, y-r//3), (r//2, r//3), 0, 0, 360, (35, 195, 78), -1)
        else:
            image[y-r:y+r, x-r:x+r] = (4, 141, 151)
            image[y-r+1:y+r-2, x-r+1:x+r-1] = (14, 206, 211)
            if control == "sloped":
                panel = image[y-r+1:y+r-2, x-r+1:x+r-1]
                panel[:, :, 0] = np.linspace(63, 78, panel.shape[1], dtype=np.uint8)
            elif control != "panel":
                cv2.ellipse(image, (x-r//4, y-r//4), (r//2, r//3), 0, 0, 360, (54, 236, 240), -1)
                cv2.circle(image, (x+r//3, y), max(1, r//6), (55, 230, 236), -1)
    if flip:
        image = image[:, ::-1].copy()
        targets = [w-1-x for x in targets]
    return cv2.convertScaleAbs(cv2.GaussianBlur(image, (3, 3), .76), alpha=contrast), targets


@pytest.mark.parametrize("r,n", [(8, 17), (10, 35), (13, 29)])
@pytest.mark.parametrize("pine", [True, False])
@pytest.mark.parametrize("flip", [True, False])
def test_individual_faces_recovered_without_filling_the_gap(r, n, pine, flip):
    for alpha in (.83, 1.04):
        image, targets = _row(r, n, pine, contrast=alpha, flip=flip)
        valid = np.ones(image.shape[:2], bool)
        valid[:, :3*r] = False
        crowns, scale = detect_scan_crowns(image, valid, r/10., planar=True)
        assert not scale
        positions = [x+w*.5 for x, y, w, h in (c.box for c in crowns)]
        assert len(positions) >= .8*len(targets)
        hits = set()
        for x in positions:
            nearest = min(targets, key=lambda c: abs(x-c))
            assert abs(x-nearest) < .65*r and nearest not in hits
            hits.add(nearest)


@pytest.mark.parametrize("r", [8, 10, 13])
def test_grid_over_a_row_is_not_the_same_as_an_invalid_region(r):
    image, targets = _row(r, 24, True)
    # Place the row at a block intersection. Off-center grid pixels should
    # not hide the visible tips. The fully obscured end must stay empty.
    sample = np.pad(image, ((11*r, 2*r), (0, 0), (0, 0)), mode="edge")
    y = 16*r
    sample[y-1:y+1, :, 1] = np.maximum(sample[y-1:y+1, :, 1], 192)
    valid = np.ones(sample.shape[:2], bool)
    valid[:, 42*r:] = False
    out = ClassicalVoxelObjectDetector().detect(sample, meta={
        "tile_px": r, "scale": r/10., "flat_rectified": True, "valid_mask": valid,
    })
    assert .75 * sum(x < 42*r for x in targets) <= len(out.trees)
    assert all(t.x < 42*r and min(abs(t.x-x) for x in targets) < .65*r for t in out.trees)


@pytest.mark.parametrize("fault", ["floating", "panel", "sloped", "clipped", "hud"])
def test_a_repeating_face_alone_does_not_prove_an_orchard(fault):
    for unit in (8, 13):
        image, _ = _row(unit, 26, False, control=fault)
        valid = np.ones(image.shape[:2], bool)
        if fault == "clipped":
            valid[6*unit:] = False
        if fault == "hud":
            valid[:] = False
        assert not detect_scan_crowns(image, valid, unit/10., planar=True)[0]



@pytest.mark.parametrize("r", [8, 10, 13])
@pytest.mark.parametrize("saturation", [215, 222, 245, 255])
def test_a_bright_stem_needs_a_distinct_shadow_and_textured_golden_crown(r, saturation):
    from maapetit.agent.navigation._orchard import _face_type

    # White balancing and height rectification change the saturation of a
    # sunlit face even when the neck and the trunk are still separable.
    patch = np.full((3*r, 2*r, 3), (29, saturation, 250), np.uint8)
    patch[r+round(1.18*r):] = (18, 250, 236)
    assert not _face_type(patch, r)
    shadow = slice(r+round(.8*r), r+round(1.15*r))
    patch[shadow] = (15, 211, 125)
    if saturation < 246:
        assert not _face_type(patch, r)
    patch[:r+r//2+1, r-2:r+2:2, 1] = saturation - 25
    assert _face_type(patch, r) == "fruit"
    patch[shadow] = (29, saturation, 250)
    assert not _face_type(patch, r)


@pytest.mark.parametrize("mode", ["flat_wasd_rows", "planar_grid"])
def test_standalone_scans_use_optical_evidence_without_inventing_a_grid(mode):
    strip, targets = _row(10, 22, False)
    image = np.full((330, WorldGrid().width*10, 3), (198, 235, 250), np.uint8)
    image[40:40+strip.shape[0], 130:130+strip.shape[1]] = strip
    source = StitchedPanorama(image, {"stitch_mode": mode}, None)
    store = Mock()
    store.publish_visual.side_effect = lambda _i, _f, _c, _o, data, *, visibility: data
    progress = Mock()
    meta, objects = save_photo(store, source, strip, "garden", ClassicalVoxelObjectDetector(), progress)
    assert meta["stitch_mode"] == mode and "world_grid" not in meta
    assert len(targets)*.8 <= len(objects.trees) <= len(targets)
    assert not any(b.covers(t.x, t.y) for t in objects.trees for b in objects.buildings)


@pytest.mark.parametrize("case", ["same_origin", "single", "independent", "conflict", "flat"])
def test_repeat_support_needs_texture_and_two_distinct_views(case):
    from maapetit.agent.navigation._scan_views import ScanViews

    image, _ = _row(10, 18, False)
    if case == "flat":
        image[:] = (10, 190, 210)
    origins = [0] if case == "single" else [0, 0 if case == "same_origin" else 45]
    tiles = [image[:, x:x+260].copy() for x in origins]
    box = (120, 40, 20, 20)
    if case == "conflict":
        tiles[1][:] = (10, 190, 210)
    transforms = {str(i): [[1., 0., x], [0., 1., 0.]] for i, x in enumerate(origins)}
    views = ScanViews(tiles, dict(H_rect=np.eye(3), scale=1., tile_transforms=transforms))
    assert views.confirms(image, box) == (case == "independent")


@pytest.mark.parametrize("r", [8, 11, 15])
def test_switchback_corners_cannot_borrow_tree_stems_from_the_wall(r):
    # Bright horizontal landings repeatedly end in a narrow vertical strip.
    # The wall below the landing is darker, including under both corners.
    for pitch in (3, 4):
        hsv = np.full((28*r, 44*r, 3), (26, 45, 235), np.uint8)
        for j in range(5):
            y = (2+j*pitch)*r
            a, b = (4*r, 40*r) if j % 2 else (6*r, 42*r)
            hsv[y:y+pitch*r, a:b] = (14, 233, 98)
            hsv[y:y+2*r, a:b] = (39, 190, 170)
            x = (38 if j % 2 else 6)*r
            hsv[y:y+pitch*r, x:x+2*r] = (40, 211, 135)
            hsv[y+r//3:y+r, a:b] = (36, 171, 211)
        strip = cv2.GaussianBlur(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), (5, 5), 1.)
        assert not detect_scan_crowns(strip, np.ones(strip.shape[:2], bool), r/10., planar=True)[0]


@pytest.mark.parametrize("r", [8, 10, 13])
def test_touching_flowers_need_their_own_center_and_shaded_base(r):
    # Use two partial groups. A missing red core in the middle of a strip
    # of identical pink faces should remain unmarked.
    hsv = np.full((14*r, 42*r, 3), (27, 42, 249), np.uint8)
    targets = []
    for k in range(16):
        x, y = (5+2*k)*r, 6*r
        if k != 7:
            hsv[y:y+2*r, x-r//2:x+r//2] = (10, 235, 70)
        hsv[y-r:y+r, x-r:x+r] = (12, 210, 168)
        hsv[y-r+1:y+r-2, x-r+1:x+r-1] = (18, 138, 244)
        if k != 11:
            cv2.circle(hsv, (x, y-r//4), r//2, (6, 216, 212), -1)
        if k not in (7, 11):
            targets.append(x)
    strip = cv2.GaussianBlur(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), (3, 3), .8)
    result, width = detect_scan_crowns(strip, np.ones(strip.shape[:2], bool), r/10., planar=True)
    assert not width and len(targets)*.75 <= len(result) <= len(targets)
    for c in result:
        assert c.species == "fruit"
        assert min(abs(x - c.box[0] - c.box[2]/2) for x in targets) < .6*r
