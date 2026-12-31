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
            if control != "panel":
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


@pytest.mark.parametrize("fault", ["floating", "panel", "clipped", "hud"])
def test_a_repeating_face_alone_does_not_prove_an_orchard(fault):
    for unit in (8, 13):
        image, _ = _row(unit, 26, False, control=fault)
        valid = np.ones(image.shape[:2], bool)
        if fault == "clipped":
            valid[6*unit:] = False
        if fault == "hud":
            valid[:] = False
        assert not detect_scan_crowns(image, valid, unit/10., planar=True)[0]


@pytest.mark.parametrize("mode", ["flat_wasd_rows", "planar_grid"])
def test_standalone_scans_use_optical_evidence_without_inventing_a_grid(mode):
    strip, targets = _row(10, 22, False)
    image = np.full((330, WorldGrid().width*10, 3), (198, 235, 250), np.uint8)
    image[40:40+strip.shape[0], 130:130+strip.shape[1]] = strip
    source = StitchedPanorama(image, {"stitch_mode": mode}, None)
    store = Mock()
    store.publish_visual.side_effect = lambda _i, _f, _c, _o, data: data
    progress = Mock()
    meta, objects = save_photo(store, source, strip, "garden", ClassicalVoxelObjectDetector(), progress)
    assert meta["stitch_mode"] == mode and "world_grid" not in meta
    assert len(targets)*.8 <= len(objects.trees) <= len(targets)
    assert not any(b.covers(t.x, t.y) for t in objects.trees for b in objects.buildings)
