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


@pytest.mark.parametrize("unit", [8, 10, 14])
def test_roof_post_and_unshaded_sign_cannot_borrow_evidence_from_an_orchard(unit):
    image, centers = _orchard(unit, 7, 3)
    ground = np.ones(image.shape[:2], bool)
    for i, w in enumerate([unit, 2*unit]):
        x = (2+6*i)*unit
        cv2.rectangle(image, (x-w//2, 14*unit), (x+w//2, 15*unit), (27, 57, 87), -1)
        cv2.rectangle(image, (x-unit, 12*unit), (x+unit-1, 14*unit-1), (65, 209, 176), -1)
    candidates, width = detect_scan_crowns(image, ground, unit/10, planar=True)
    assert candidates and not width
    assert all(min((x+w/2-i)**2 + (y+h/2-j)**2 for i, j in centers) < unit**2
               for x, y, w, h in (c.box for c in candidates))


@pytest.mark.parametrize("factor", [.80, .93, 1.06, 1.20])
def test_planting_and_post_patterns_are_independent_of_image_brightness(factor):
    for control in ("", "paving", "fence", "roof"):
        image, centers = _orchard(10, 8, 4, control=control)
        image = cv2.convertScaleAbs(image, alpha=factor)
        hits, _ = detect_scan_crowns(image, np.ones(image.shape[:2], bool), 1., planar=True)
        if control:
            assert not hits
        else:
            assert .75*len(centers) <= len(hits) <= len(centers)


@pytest.mark.parametrize("unit,hue", [(8, 48), (10, 55), (14, 62)])
def test_cool_grass_does_not_hide_conifers_or_promote_the_cliff_below_them(unit, hue):
    hsv = np.full((20*unit, 44*unit, 3), (hue, 162, 163), np.uint8)
    xs = list(range(5*unit, 42*unit, 6*unit))
    for x in xs:
        # A pale green tip above a rounded cool shadow with a blue lower rim.
        cv2.ellipse(hsv, (x, 5*unit), (round(1.3*unit), 2*unit), 0, 0, 360, (hue+22, 185, 110), -1)
        cv2.ellipse(hsv, (x, 4*unit), (unit, unit), 0, 0, 360, (hue+9, 170, 221), -1)
        cv2.ellipse(hsv, (x, 6*unit), (unit, unit), 0, 0, 360, (hue+36, 175, 85), -1)
        # Square paving close to a continuous dark ledge is not a tree.
        hsv[12*unit:14*unit, x-unit:x+unit] = (hue+8, 169, 218)
    hsv[14*unit:16*unit, :] = (hue+30, 185, 86)
    image = cv2.cvtColor(cv2.GaussianBlur(hsv, (3, 3), .75), cv2.COLOR_HSV2BGR)
    valid = np.ones(image.shape[:2], bool)
    valid[:, xs[-1]-2*unit:] = False
    crowns, _ = detect_scan_crowns(image, valid, unit/10, planar=True)
    assert len(crowns) == len(xs)-1 and all(c.species == "plain" for c in crowns)
    for sample, cx in zip(sorted(crowns, key=lambda c: c.box[0]), xs):
        x, y, w, h = sample.box
        assert abs(x+w/2-cx) < .5*unit and abs(y+h/2-5*unit) < .65*unit


@pytest.mark.parametrize("r", [8, 10, 13])
def test_cool_shadow_from_a_ledge_cannot_become_a_conifer(r):
    hsv = np.full((13*r, 39*r, 3), (61, 175, 144), np.uint8)
    for x in range(4*r, 36*r, 6*r):
        # Compact grass patches, then a desaturated stone step below each patch.
        hsv[4*r:6*r, x-r:x+r] = (70, 184, 207)
        hsv[6*r:8*r, x-r:x+r] = (89, 124, 83)
    image = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    assert not detect_scan_crowns(image, np.ones(image.shape[:2], bool), r/10., planar=True)[0]


@pytest.mark.parametrize("r", [8, 10, 14])
def test_partly_occluded_stem_requires_an_independent_local_shadow(r):
    for shadow, stem, clipped in [(True, True, False), (False, True, False), (True, False, False), (True, True, True)]:
        hsv = np.full((14*r, 19*r, 3), (43, 34, 201), np.uint8)
        hsv[4*r:6*r, 7*r:9*r] = (38, 180, 211)
        hsv[5*r:6*r, 7*r:9*r] = (38, 180, 172)
        if shadow:
            hsv[6*r:7*r, 7*r+r//2:8*r+r//2] = (59, 125, 61)
        if stem:
            hsv[7*r-max(1,r//6):7*r, 7*r+r//2:8*r+r//2] = (19, 143, 71)
        valid = np.ones(hsv.shape[:2], bool)
        if clipped:
            valid[7*r-1:] = False
        image = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        result, width = detect_scan_crowns(image, valid, r/10., planar=True)
        assert len(result) == int(shadow and stem and not clipped)
        assert not width


def test_rare_blossoms_still_need_a_colored_center_when_optical_scale_is_unknown():
    hsv = np.full((270, 565, 3), (57, 168, 162), np.uint8)
    for x in range(55, 500, 75):
        cv2.ellipse(hsv, (x, 75), (13, 21), 0, 0, 360, (78, 192, 100), -1)
        cv2.circle(hsv, (x, 65), 10, (68, 173, 222), -1)
        cv2.circle(hsv, (x, 85), 10, (89, 192, 86), -1)
    for x in [98, 215]:
        hsv[162:182, x-10:x+10] = (13, 85, 232)
    hsv[166:178, 92:104] = (2, 137, 215)
    image = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    result, width = detect_scan_crowns(image, np.ones(image.shape[:2], bool), 1., planar=True)
    fruits = [c for c in result if c.species == "fruit"]
    assert not width and len(fruits) == 1 and 80 < fruits[0].box[0] < 100


@pytest.mark.parametrize("unit", [8, 10, 14])
def test_an_adjacent_component_cannot_inherit_stems_from_an_orchard(unit):
    from maapetit.agent.navigation._orchard import orchard_boxes

    # The lower-left grove has stems. The right-hand panel has the same
    # shade and seams but is disconnected, inside the L-shaped bounding box.
    image, _ = _orchard(unit, 9, 5)
    x, y = 6*unit, 4*unit
    w, h = 19*unit, round(1.86*unit)*5
    image[y+3*unit:y+h+unit, x+8*unit:x+9*unit] = (213, 239, 252)
    image[y+3*unit:y+4*unit, x+8*unit:x+w] = (213, 239, 252)
    image[y+h:, x+8*unit:x+w] = (213, 239, 252)
    member = np.ones((h, w), bool)
    member[3*unit:, 8*unit:] = False
    parts = [((x, y, w, h), member)]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    boxes = list(orchard_boxes(hsv, np.ones(image.shape[:2], bool), parts, unit/10.))
    assert boxes
    assert all(member[b+bh//2-y, a+bw//2-x] for a, b, bw, bh in boxes)
