"""Coordinate safety for pitched island scans, independent of any recorded player map."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action._island_flat import filter_objects_by_nav_world
from maapetit.agent.navigation._panorama_rigid import check_short_pan, prepare_rigid_tile_features
from maapetit.agent.navigation._scan_crowns import Crown, detect_scan_crowns, scan_crowns
from maapetit.agent.navigation.island_cache import IslandCacheStore, default_overrides
from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector, MapObjectResult, TreeObject, merge_objects_incremental
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.scan_alignment import ScanAlignment
from maapetit.agent.navigation.scan_registration import ScanRegistrationError, register_scan, remap_tree_marks


def island():
    mask = np.zeros((56, 64), np.uint8)
    mask[5:51, 4:58] = 1
    mask[10:46, 9:53] = 0
    mask[5:7, 4:9] = 0
    mask[44:48, 38:46] = 1
    image = np.zeros((560, 640, 3), np.uint8)
    image[:] = (152, 120, 45)
    image[cv2.resize(mask, (640, 560), interpolation=cv2.INTER_NEAREST) > 0] = (128, 210, 230)
    return image, mask > 0


def tree(uid: str, x: float, y: float) -> TreeObject:
    return TreeObject(uid, x, y, x, y + 12, "plain", False, 0.95, 0.1, (int(x) - 12, int(y) - 14, 24, 28))


def test_shore_registration_moves_every_layer_and_preserves_ids() -> None:
    image, beach = island()
    rotate = cv2.getRotationMatrix2D((320, 280), 2, 1.0)
    moved = cv2.warpAffine(image, rotate, (640, 560))
    x, y = rotate @ np.array([182., 240., 1.])
    previous = MapObjectResult(trees=[tree("known", 182, 240)])
    objects = MapObjectResult(trees=[tree("redetected", x, y)])
    old_marks = {**default_overrides(), "revision": 3, "map_pins": [{"name": "home", "x": 182, "y": 240}],
                 "nav_blocks": [[168, 226, 28, 28]]}
    first = register_scan(moved, objects, beach, previous=image, old_objects=previous, overrides=old_marks)
    assert first and first.old_objects
    assert first.image.shape == (56 * 16, 64 * 16, 3)
    assert not first.valid[0, 0] and first.valid[300, 300]
    assert first.shoreline_coverage(beach) == 1.
    clipped = first.valid.copy()
    clipped[:, :96] = False
    assert replace(first, valid=clipped).shoreline_coverage(beach) < .99
    assert old_marks["revision"] == 3 and first.overrides["revision"] == 4
    px, py = first.objects.trees[0].x, first.objects.trees[0].y
    pin = first.overrides["map_pins"][0]
    assert (pin["x"], pin["y"]) == pytest.approx((px, py), abs=5)
    left, top, w, h = first.overrides["nav_blocks"][0]
    assert left < px < left + w and top < py < top + h
    assert merge_objects_incremental(first.old_objects, first.objects).trees[0].id == "known"

    meta = {"scan_alignment": first.alignment.describe()}
    restored = ScanAlignment.restore(meta, first.image.shape[1], first.image.shape[0])
    assert restored and restored.to_scan((px, py)) == pytest.approx((x, y))
    # Matching uses the map for anchor hints but the original scan for drag distances.
    center = restored.to_map(x + 214, y - 63)
    delta = restored.map_delta(214, -63)
    assert (px + delta[0], py + delta[1]) == pytest.approx(center)
    assert restored.scan_delta(*delta) == pytest.approx((214, -63))
    assert restored.map_transform(rotate) @ np.array([182., 240., 1.]) == pytest.approx((px, py))
    again = register_scan(moved, objects, beach, previous=first.image, previous_meta=meta,
                          old_objects=first.objects, overrides=first.overrides)
    assert again and again.overrides == first.overrides
    assert again.old_objects == first.objects


def test_missing_or_mismatched_shore_never_replaces_registered_geometry() -> None:
    image, beach = island()
    empty = np.zeros_like(image)
    assert ScanAlignment.fit(empty, beach) is None
    assert ScanAlignment.fit(image, np.zeros_like(beach)) is None
    assert ScanAlignment.fit(image, np.triu(np.ones_like(beach), k=8)) is None
    fit = ScanAlignment.fit(image, beach)
    assert fit
    aligned = fit.render(image)
    bad = {"scan_alignment": {**fit.describe(), "to_map": [[1, 0, np.inf], [0, 1, 0]]}}
    assert ScanAlignment.restore(bad, aligned.shape[1], aligned.shape[0]) is None
    with pytest.raises(ScanRegistrationError, match="ScanAlignmentLost"):
        register_scan(empty, MapObjectResult(), beach, previous=aligned,
                      previous_meta={"scan_alignment": fit.describe()}, overrides=default_overrides())
    with pytest.raises(ScanRegistrationError, match="MarkerOutsideMap"):
        register_scan(image, MapObjectResult(), beach, previous=image,
                      overrides={"map_pins": [{"name": "gone", "x": -500, "y": 10}]})


def test_rebuild_discards_only_unmarked_detections_when_old_shore_is_broken() -> None:
    image, beach = island()
    broken = np.full_like(image, 88)
    old = MapObjectResult(trees=[tree("stale", 123, 241)])
    result = register_scan(image, MapObjectResult(), beach, previous=broken,
                           old_objects=old, overrides=default_overrides())
    assert result and not result.old_objects and result.overrides == default_overrides()
    for change in ({"map_pins": [{"x": 32, "y": 120}]}, {"forced_ids": ["stale"]}, {"nav_blocks": [[2, 4, 6, 8]]}):
        with pytest.raises(ScanRegistrationError, match="PreviousAlignmentUnavailable"):
            register_scan(image, MapObjectResult(), beach, previous=broken, old_objects=old,
                          overrides={**default_overrides(), **change})


def test_merge_consolidates_duplicate_exclusions_and_never_reuses_a_marked_id() -> None:
    old = MapObjectResult(trees=[tree("top", 50, 76), tree("bottom", 50, 95), tree("removed", 37, 180)])
    fresh = MapObjectResult(trees=[tree("new", 50, 90), tree("other", 93, 201)])
    merged = merge_objects_incremental(old, fresh, reserved_ids=frozenset({"tree_0001"}))
    assert [t.id for t in merged.trees] == ["bottom", "tree_0002"]
    marks = {**default_overrides(), "excluded_ids": ["top", "removed"], "forced_ids": ["bottom"],
             "miss_counts": {"top": 1, "bottom": 2}}
    result = remap_tree_marks(old, merged, marks, 16)
    assert result["excluded_ids"] == ["bottom", "removed"]
    assert not result["forced_ids"] and result["miss_counts"] == {"bottom": 2}
    assert result["revision"] == 1 and marks["revision"] == 0


def test_clipped_pan_repairs_only_a_better_unambiguous_overlap() -> None:
    noise = np.random.default_rng(12).integers(0, 256, (240, 384), dtype=np.uint8)
    left, right = prepare_rigid_tile_features([noise[:, :360], noise[:, 24:]])
    bad = cv2.getRotationMatrix2D((180., 120.), 4, 1.0)
    repair = check_short_pan(left, right, bad)
    assert repair is not None and np.allclose(repair, [[1, 0, -24], [0, 1, 0]])
    assert check_short_pan(left, right, repair) is None
    assert check_short_pan(left, replace(right, hp=np.zeros_like(right.hp)), bad) is None
    repeated = np.tile(noise[:, :12], (1, 31))
    a, b = prepare_rigid_tile_features([repeated[:, :360], repeated[:, 5:365]])
    assert check_short_pan(a, b, bad) is None


def test_planar_lawn_separates_shaded_pines_and_short_square_fruit():
    hsv = np.full((270, 410, 3), (52, 203, 159), np.uint8)
    for x in range(46, 400, 70):
        cv2.ellipse(hsv, (x, 70), (14, 21), 0, 0, 360, (64, 170, 198), -1)
    hsv[71:94, :, 2] = 110
    hsv[142:161, 100:122] = (35, 173, 216)
    hsv[140:180, 225:254] = (64, 170, 190)  # flat paint, no shading
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    crowns, width = scan_crowns(bgr, np.ones(hsv.shape[:2], bool), 1., planar=True)
    assert 27 <= width <= 30
    assert sum(p.species == "plain" for p in crowns) == 6
    assert sum(p.species == "fruit" for p in crowns) == 1


@pytest.mark.parametrize("unit", [16, 32])
@pytest.mark.parametrize("lawn", [True, False])
def test_grid_overlay_neither_hides_shaded_pines_nor_adds_a_row_of_trees(unit, lawn):
    background = (53, 195, 160) if lawn else (28, 7, 248)
    hsv = np.full((320, 480, 3), background, np.uint8)
    centers = [(x, y) for y in (78, 230) for x in (50, 110, 214, 270, 372, 428)]
    for x, y in centers:
        cv2.ellipse(hsv, (x, y), (14, 21), 0, 0, 360, (64, 170, 198), -1)
        hsv[y+1:y+22, x-15:x+16, 2] = 110
    hsv[115:152, 220:246] = (64, 170, 190)  # unshaded roof
    original = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    image = cv2.resize(original, None, fx=unit/10, fy=unit/10, interpolation=cv2.INTER_NEAREST)
    image[::16*unit] = image[:, ::16*unit] = (10, 255, 30)
    valid = np.ones(image.shape[:2], bool)
    valid[:16*unit, :8*unit] = False
    result = ClassicalVoxelObjectDetector().detect(image, meta={
        "tile_px": unit, "scale": unit/10, "flat_rectified": True, "valid_mask": valid,
    })
    assert len(result.trees) == len(centers)-1
    for x, y in centers[1:]:
        found = [tree for tree in result.trees if np.hypot(tree.x/unit-x/10, tree.y/unit-y/10) < .5]
        assert len(found) == 1 and found[0].species == "plain"


@pytest.mark.parametrize("unit", [16, 32])
@pytest.mark.parametrize("hue", [7, 15])
def test_grid_supplement_needs_a_petalled_center_to_distinguish_paving(unit, hue):
    hsv = np.full((240, 440, 3), (25, 12, 240), np.uint8)
    for x in range(40, 440, 70):
        cv2.ellipse(hsv, (x, 65), (15, 21), 0, 0, 360, (68, 158, 190), -1)
    hsv[66:92, :, 2] = 105
    # Sand scallops, two adjacent paved squares and a roof have the same
    # apparent size as a real flowering crown, even when their hue shifts.
    cv2.ellipse(hsv, (40, 169), (11, 11), 0, 0, 360, (hue, 73, 237), -1)
    for y in (145, 171):
        hsv[y:y+22, 100:121] = (hue, 63, 208)
    hsv[156:181, 169:190] = (hue, 103, 206)
    for x, core in ((240, 178), (360, 3)):
        cv2.ellipse(hsv, (x, 166), (11, 10), 0, 0, 360, (12, 37, 234), -1)
        cv2.circle(hsv, (x, 166), 6, (core, 82, 219), -1)
    image = cv2.resize(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), None,
                       fx=unit/10, fy=unit/10, interpolation=cv2.INTER_NEAREST)
    result = ClassicalVoxelObjectDetector().detect(image, meta={"tile_px": unit, "chunk_grid": {}})
    fruit = [t for t in result.trees if t.y/unit > 11]
    assert sorted(round(t.x/unit) for t in fruit) == [24, 36]
    assert all(t.species == "fruit" for t in fruit)


def test_pitched_crowns_use_optical_width_and_ignore_grass_roofs_and_hidden_parts() -> None:
    hsv = np.zeros((280, 440, 3), np.uint8)
    hsv[:] = (25, 16, 244)
    for x in (50, 118, 188, 256, 324, 392):
        cv2.ellipse(hsv, (x, 68), (15, 21), 0, 0, 360, (48, 156, 199), -1)
    hsv[69:93, :, 2] = 119
    cv2.rectangle(hsv, (31, 155), (72, 197), (53, 141, 175), -1)
    cv2.rectangle(hsv, (111, 155), (148, 193), (38, 219, 178), -1)
    cv2.ellipse(hsv, (227, 161), (12, 15), 0, 0, 360, (16, 115, 218), -1)
    for x in (290, 330):
        cv2.ellipse(hsv, (x, 174), (16, 15), 0, 0, 360, (35, 161, 199), -1)
    hsv[171:177, 302:317] = (35, 161, 199)
    valid = np.ones(hsv.shape[:2], dtype=bool)
    valid[:, 370:] = False
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    crowns, width = scan_crowns(bgr, valid, 1.0)
    assert 28 <= width <= 32
    assert sum(c.species == "plain" for c in crowns) == 5
    assert sum(c.species == "fruit" for c in crowns) == 3
    assert scan_crowns(bgr, np.zeros_like(valid), 1.0) == ([], 0)



@pytest.mark.parametrize(("pine_hue", "fruit_hue"), [(42, 34), (76, 41)])
def test_shaded_canopies_set_scale_across_lighting_and_reject_post_and_hedge(pine_hue, fruit_hue):
    hsv = np.full((280, 460, 3), (25, 16, 244), np.uint8)
    for i, x in enumerate(range(40, 440, 70)):
        cv2.ellipse(hsv, (x, 65), (15, 21), 0, 0, 360, (pine_hue, 120 + i * 18, 190), -1)
    hsv[66:92, :, 2] = 105
    # Short pink crown beside a uniformly ochre offshore post of the same size.
    cv2.ellipse(hsv, (42, 158), (10, 12), 0, 0, 360, (14, 78, 216), -1)
    cv2.rectangle(hsv, (88, 146), (108, 170), (21, 108, 232), -1)
    cv2.rectangle(hsv, (145, 147), (166, 179), (fruit_hue, 158, 206), -1)
    # Two roof and hedge shapes can be split into plausible small fragments.
    cv2.rectangle(hsv, (220, 146), (246, 206), (40, 168, 210), -1)
    cv2.rectangle(hsv, (290, 146), (334, 198), (41, 150, 211), -1)
    hsv[172:207, 220:335, 2] = 115
    image = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    result = ClassicalVoxelObjectDetector().detect(image, meta={
        "scale": 1., "tile_px": 6., "unwarp": {"model": "spherical_pinhole_v2", "y_stretch": 1.31},
    })
    assert 29 <= result.meta["canopy_px"] <= 32
    assert [round(t.x) for t in result.trees if t.species == "plain"] == [40, 110, 180, 250, 320, 390]
    assert [round(t.x) for t in result.trees if t.species == "fruit"] == [42, 156]


def test_planar_crowns_separate_fences_and_keep_a_shaded_yellow_tree_intact() -> None:
    hsv = np.full((252, 460, 3), (25, 14, 240), np.uint8)
    for x in range(40, 440, 70):
        cv2.ellipse(hsv, (x, 65), (15, 21), 0, 0, 360, (68, 158, 190), -1)
    hsv[66:92, :, 2] = 105
    # A fence joins two pine crowns. A nearby dark stripe splits a gold crown.
    hsv[62:66, 40:110] = (50, 156, 119)
    cv2.ellipse(hsv, (240, 176), (12, 15), 0, 0, 360, (26, 218, 243), -1)
    hsv[160:192, 238:242] = (26, 213, 189)
    hsv[160:192, 320:342] = (26, 213, 187)
    crowns, _ = scan_crowns(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), np.ones(hsv.shape[:2], bool), 1., planar=True)
    assert sum(c.species == "plain" for c in crowns) == 6
    fruit = [c for c in crowns if c.species == "fruit"]
    assert len(fruit) == 1
    left, _, width, _ = fruit[0].box
    assert left < 240 < left + width


def test_pale_blossoms_need_a_red_center_and_a_distinct_petal_ring() -> None:
    hsv = np.full((240, 460, 3), (25, 12, 240), np.uint8)
    for x in range(40, 440, 70):
        cv2.ellipse(hsv, (x, 65), (15, 21), 0, 0, 360, (68, 158, 190), -1)
    hsv[66:92, :, 2] = 105
    # The pale edge drops out of the normal pink mask. The center can
    # straddle both ends of OpenCV's circular hue range.
    for x in (60, 150, 240, 300, 350, 405):
        cv2.ellipse(hsv, (x, 166), (11, 10), 0, 0, 360, (12, 37, 234), -1)
    for x, hue in ((60, 178), (150, 3), (240, 15), (405, 178)):
        cv2.circle(hsv, (x, 166), 6, (hue, 82, 219), -1)
    cv2.ellipse(hsv, (300, 166), (11, 10), 0, 0, 360, (178, 82, 219), -1)
    # A corrected sunset cliff can have a red patch but no pale rim.
    cv2.ellipse(hsv, (350, 166), (11, 10), 0, 0, 360, (12, 47, 223), -1)
    cv2.circle(hsv, (350, 166), 6, (178, 57, 218), -1)
    valid = np.ones(hsv.shape[:2], bool)
    valid[:, 390:] = False
    crowns, _ = detect_scan_crowns(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), valid, 1., planar=True)
    fruit = [c.box for c in crowns if c.species == "fruit"]
    assert sorted(round(x + w / 2) for x, _, w, _ in fruit) == [60, 150]


def test_warm_scan_needs_clipping_and_matching_crown_scale_for_supplement(monkeypatch):
    image = np.full((120, 180, 3), (170, 246, 252), np.uint8)
    image[40:80, 20:60] = (2, 166, 100)
    valid = np.ones(image.shape[:2], dtype=bool)
    first = Crown((24, 48, 20, 24), "plain", .91)
    extra = Crown((96, 48, 20, 24), "fruit", .87)
    adjusted_width = 20.
    calls = []

    def crowns(frame, valid, scale, *, planar, groups=False):
        assert groups == (frame is image and planar)
        calls.append(frame)
        if frame is image:
            return [first], 20.
        assert frame[50, 32, 0] > 30
        return [replace(first, box=(26, 50, 20, 24)), extra], adjusted_width

    monkeypatch.setattr("maapetit.agent.navigation._scan_crowns.scan_crowns", crowns)
    assert detect_scan_crowns(image, valid, 1., planar=True) == ([first, extra], 20.)
    assert len(calls) == 2 and image[50, 32, 0] == 2
    adjusted_width = 10.
    assert detect_scan_crowns(image, valid, 1., planar=True) == ([first], 20.)
    calls.clear()
    assert detect_scan_crowns(image, valid, 1., planar=False) == ([first], 20.)
    image[40:80, 20:60, 0] = 88
    assert detect_scan_crowns(image, valid, 1., planar=True) == ([first], 20.)
    assert len(calls) == 2


def test_registered_scan_verifies_tree_support_without_erasing_shore_or_small_holes():
    coverage = np.ones((22, 30), np.float32)
    coverage[6:10, 11:16] = 0
    coverage[14, 20] = 0
    sea = np.zeros_like(coverage, dtype=bool)
    sea[:, :6] = True
    world = SimpleNamespace(
        nav=SimpleNamespace(coverage=coverage, height=np.zeros_like(coverage)),
        grid=SimpleNamespace(width=30, height=22), layers={"SeaCatchingArea": SimpleNamespace(mask=sea)},
    )
    sea[7, 1] = False
    field = np.zeros_like(sea)
    field[17:19, 23:26] = True
    world.layers["Farmland"] = SimpleNamespace(mask=field)
    coverage[16, 10:16] = 0
    posts = [tree("offshore", 25, 85), tree("roof", 135, 75), tree("eave", 115, 55), tree("field", 245, 175)]
    plants = [tree("shore", 55, 135), tree("trunk", 205, 145), tree("row", 125, 165),
              replace(tree("behind-roof", 135, 55), trunk=(135., 45.))]
    raw = MapObjectResult(trees=posts + plants)
    checked = filter_objects_by_nav_world(raw, world, 10, registered_scan=True)
    assert checked.trees == plants and checked.meta["nvdb_filtered_trees"] == len(posts)
    assert checked.meta["plain_count"] == len(plants) and checked.meta["fruit_count"] == 0
    assert filter_objects_by_nav_world(raw, world, 10, registered_scan=False) is raw
    coverage[:] = 0
    assert filter_objects_by_nav_world(raw, world, 10, registered_scan=True) is raw


def test_registered_scan_and_preview_keep_margins_clear_without_changing_localization(tmp_path: Path) -> None:
    store = IslandCacheStore(tmp_path)
    image = np.zeros((96, 2304, 3), np.uint8)
    image[:, 16:-16] = (33, 99, 177)
    full = store.save_pano("island", image, transparent_edges=True)
    thumb = full.with_name("pano_preview.png")
    for file in (full, thumb):
        decoded = cv2.imdecode(np.frombuffer(file.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
        assert decoded.shape[2] == 4
        assert decoded[30, 0, 3] == 0 and decoded[30, 200, 3] == 255
    np.testing.assert_array_equal(store.load_pano("island"), image)
    store.save_pano("island", image)
    assert not thumb.exists() and thumb.with_suffix(".jpg").is_file()
    store.save_pano("island", image[:, :1024], transparent_edges=True)
    assert not thumb.exists() and not thumb.with_suffix(".jpg").exists()



def test_panorama_reprobe_and_publication_use_a_common_source_frame(tmp_path: Path) -> None:
    image, beach = island()
    fit = ScanAlignment.fit(image, beach)
    assert fit
    aligned = fit.render(image)
    meta = {
        "scan_alignment": fit.describe(), "tile_w": 320, "tile_h": 144,
        "canvas_w": aligned.shape[1], "canvas_h": aligned.shape[0],
    }
    cache, _ = IslandPanoramaCache.from_memory(aligned, meta, cache_dir=tmp_path)
    x, y = fit.to_map(300, 240)
    target = fit.to_map(409, 202)
    delta, viewport = cache.reprobe_geometry(target, (x - 160, y - 72))
    assert delta == pytest.approx((109, -38)) and viewport == (320, 144)
    snapshot = cache.stitched_panorama({"game_cache": {"id": 7}, "map_revision": "previous"})
    assert snapshot.metadata["game_cache"] == {"id": 7} and "map_revision" not in snapshot.metadata
    assert "game_cache" not in cache.stitched_panorama().metadata


def test_landmark_projection_shares_one_transform_and_uses_loaded_canvas_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A saved canvas may still have the old scan dimensions after terrain alignment.
    image = np.zeros((60, 80, 3), np.uint8)
    image[13, 48] = 250
    cache, rect = IslandPanoramaCache.from_memory(image, {
        "canvas_w": 800, "canvas_h": 600, "viewport_roi": [0, 0, 80, 60], "scale": 0.5,
        "H_rect": [[1, 0, 6], [0, 1, 4], [0, 0, 1]],
    }, cache_dir=tmp_path)
    assert cache.reprobe_geometry((40, 30), None) == ((0, 0), (40, 30))
    hints = []

    def matched(frame, **options):
        hints.append(options["hint_xy"])
        assert options["tile_preprocessor"] is not None
        return True, np.array([[0., -1., 60.], [1., 0., 5.]]), 0.95

    monkeypatch.setattr(cache, "match_frame_transform", matched)
    for hint in ((46., 12.), (74., 20.), (95., 65.)):
        result = cache.match_landmarks(
            image, [(10., 20.), (20., 20.), (10., 10.)], rect,
            min_conf=0.5, player_mask_fn=lambda _: None, hint_xy=hint,
        )
        assert result == ([(48., 13.), (48., 18.), (53., 13.)], 0.95)
    assert hints == [(58., 15.), (74., 20.), None]


def test_landmark_must_fall_on_the_scan_even_if_a_candidate_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = np.zeros((60, 80, 3), np.uint8)
    image[20, 20] = image[-1, -1] = 255
    cache, rect = IslandPanoramaCache.from_memory(
        image, {"viewport_roi": [0, 0, 80, 60]}, cache_dir=tmp_path,
    )
    monkeypatch.setattr(cache, "match_frame_transform", lambda *args, **kwargs: (True, np.eye(2, 3), 1.0))

    def locate(x, y):
        return cache.match_landmarks(
            image, [(x, y), (20., 20.)], rect, min_conf=0.5, player_mask_fn=lambda _: None, hint_xy=None,
        )

    assert locate(79.9, 59.9) is not None
    for point in ((80., 59.), (-1., 20.), (33., 33.), (79., 60.)):
        assert locate(*point) is None


def test_registration_requires_marker_evidence_independent_of_background_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maapetit.agent.navigation import _pose_reprobe as probe
    from maapetit.agent.navigation._player_adaptive import AdaptivePlayerResult
    from maapetit.agent.navigation.map_player_locator import MapPlayerLocateState

    frame, beach = island()
    alignment = ScanAlignment.fit(frame, beach)
    assert alignment
    cache, rect = IslandPanoramaCache.from_memory(
        alignment.render(frame), {"scan_alignment": alignment.describe()}, cache_dir=tmp_path,
    )
    identity = np.eye(2, 3, dtype=np.float64)
    monkeypatch.setattr(cache, "match_frame_transform", lambda *args, **kwargs: (True, identity, 0.98))
    # A high-scoring decoration with an excellent map match is not a player.
    arrow = AdaptivePlayerResult(found=True, source="arrow", foot_xy=(500., 290.))
    monkeypatch.setattr(probe, "_locate_player_adaptive", lambda *args, **kwargs: arrow)
    plates = SimpleNamespace(primary=None, all_detections=())
    monkeypatch.setattr(probe, "locate_map_player", lambda *args, **kwargs: plates)
    assert probe.locate_player_on_pano_detailed(cache, frame, rect) is None
    arrow = replace(arrow, ambiguous=True, discovered_name="candidate")
    plate = SimpleNamespace(
        state=MapPlayerLocateState.IN_VIEW, effective_foot_pos=(610., 330.), name_text=None, nameplate_bbox=None,
        orange_arrow=SimpleNamespace(compass_heading_deg=90., is_blurred=False), source="nameplate_anchor",
    )
    plates.primary = plate
    plates.all_detections = (plate,)
    result = probe.locate_player_on_pano_detailed(cache, frame, rect)
    assert result and result.frame_xy == plate.effective_foot_pos
    plates.all_detections = (plate, plate)
    assert probe.locate_player_on_pano_detailed(cache, frame, rect) is None
