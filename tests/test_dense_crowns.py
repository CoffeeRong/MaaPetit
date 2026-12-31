"""A touching orchard has independent crown faces even when no pines establish scale."""
import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._scan_crowns import detect_scan_crowns
from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector


def _orchard(unit, columns, rows, *, control="", flip=False):
    pitch = unit * 2
    height = round(1.86 * unit)
    image = np.full(((rows+5)*pitch, (columns+6)*pitch, 3), (213, 239, 252), np.uint8)
    centers = []
    for j in range(rows):
        for i in range(columns):
            x = 3*pitch + i*pitch + (pitch//2 if j % 2 else 0)
            y = 2*pitch + j*height
            centers.append((x+unit, y+height//2))
            if control != "paving":
                cv2.rectangle(image, (x+unit//2, y+height-1), (x+unit*3//2, y+height+unit//2),
                              (27, 57, 87), -1)
            panel = image[y:y+height, x:x+pitch]
            panel[:] = (58, 153, 130)
            if control in ("roof", "fence"):
                panel[:] = (42, 184, 154)
                panel[-unit//3:] = (33, 125, 82)
                if control == "fence":
                    panel[:, :2] = (45, 94, 66)
                continue
            color = (58, 232, 227) if j == 0 and rows > 2 else (66, 207, 175)
            cv2.rectangle(panel, (1, 1), (pitch-2, height-4), color, -1)
            cv2.ellipse(panel, (unit, height//2-1), (unit-2, height//2-2), 0, 0, 360,
                        tuple(min(255, v+15) for v in color), -1)
            cv2.circle(panel, (unit, height//3), max(1, unit//7), (142, 230, 217), -1)
    if control == "water":
        image[:] = (191, 165, 95)
        image[::height, :] = (123, 176, 156)
    if flip:
        image = image[:, ::-1].copy()
        centers = [(image.shape[1]-1-x, y) for x, y in centers]
    return cv2.GaussianBlur(image, (3, 3), .7), centers


@pytest.mark.parametrize("unit", [8, 10, 14])
@pytest.mark.parametrize("shape", [(6, 2), (10, 4)])
@pytest.mark.parametrize("flip", [True, False])
def test_orchards_have_one_marker_per_supported_face_without_mature_pines(unit, shape, flip):
    image, centers = _orchard(unit, *shape, flip=flip)
    valid = np.ones(image.shape[:2], bool)
    candidates, _ = detect_scan_crowns(image, valid, unit/10, planar=True)
    matched = []
    for candidate in candidates:
        x, y, w, h = candidate.box
        squared = [(x+w*.5-cx)**2+(y+h*.5-cy)**2 for cx, cy in centers]
        assert min(squared) < (.83 * unit)**2
        matched.append(int(np.argmin(squared)))
    assert len(set(matched)) == len(matched) >= .75 * len(centers)


@pytest.mark.parametrize("control", ["roof", "fence", "paving", "water", "hud", "cut"])
def test_repeated_roofs_or_cells_cannot_supply_their_own_trunk_evidence(control):
    for unit in (8, 11):
        image, _ = _orchard(unit, 7, 3, control=control)
        valid = np.ones(image.shape[:2], bool)
        if control == "hud":
            valid[:] = False
        if control == "cut":
            valid[unit*4+round(1.86*unit)*3:] = False
        assert not detect_scan_crowns(image, valid, unit/10, planar=True)[0]


def test_detecting_a_dense_group_does_not_duplicate_markers_or_block_them_as_buildings():
    image, centers = _orchard(10, 8, 3)
    detector = ClassicalVoxelObjectDetector()
    meta = {"planar_grid": True, "tile_px": 10.}
    out = detector.detect(image, meta=meta)
    assert len(out.trees) >= len(centers)*.75
    for tree in out.trees:
        assert not any(b.covers(tree.x, tree.y) for b in out.buildings)
    assert all((a.x-b.x)**2+(a.y-b.y)**2 > 100 for j, a in enumerate(out.trees) for b in out.trees[:j])
