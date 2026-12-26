"""Max-zoom sweep regressions with synthetic, non-private camera frames."""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action._island_flat import prepare_scan_canvas, rectify_flat_pano
from maapetit.agent.navigation._panorama_planar import GridAlignmentError, stitch_zoom_grid
from maapetit.agent.navigation.bundle_stitcher import largest_valid_rect
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.map_rectify import transform_points
from maapetit.agent.navigation.scan_registration import adjust_scan_geometry
from maapetit.agent.navigation.seam_compositor import _apply_gain


def _sweep(tmp_path: Path):
    cache = IslandPanoramaCache(cache_dir=tmp_path, scale=1.)
    _, rect = cache.max_zoom_rectification()
    w, h = 1120, 398
    texture = np.random.default_rng(219).integers(32, 216, (h + 300, w + 880, 3), np.uint8)
    texture = cv2.GaussianBlur(texture, (7, 7), 1.5)
    # The final south pan is clamped. An extra north row can have a negative index.
    cells = [(r - 1, c) for r in range(3) for c in (range(3) if r % 2 == 0 else reversed(range(3)))]
    origins = [(c * 440, (0, 215, 280)[r + 1]) for r, c in cells]
    frames = [
        cv2.warpPerspective(texture[y:y+h, x:x+w], rect, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        for x, y in origins
    ]
    return frames, cells, rect, origins


def test_cropped_grid_projects_a_live_landmark_into_the_same_pixel(tmp_path: Path) -> None:
    frames, cells, rect, origins = _sweep(tmp_path)
    image, meta = stitch_zoom_grid(frames, cells, rect, step=(440, 215), scale=.5, canvas_limit=(2200, 960))
    quality = meta["stitch_quality"]
    assert quality["row_support"] == [3, 3]
    left, top, right, bottom = quality["crop_xyxy"]
    assert left > 0 and .9 < quality["retained"] < 1
    assert image.shape[:2] == (round((bottom-top)/2), round((right-left)/2))
    assert np.all(image.max(axis=2) > 6)
    for i, (x, y) in enumerate(origins):
        matrix = np.asarray(meta["tile_transforms"][str(i)])
        np.testing.assert_allclose(matrix[:, 2], [(x-left)/2, (y-top)/2], atol=.51)
    meta.update(zoom="max", scale=.5)
    cache, h_rect = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[72:470, 90:1210] = frames[4]
    point = (330., 228.)
    result = cache.match_landmarks(frame, [point], h_rect, min_conf=.5, player_mask_fn=lambda _: None, hint_xy=None)
    assert result
    local = transform_points([(point[0] - 90, point[1] - 72)], rect)[0]
    target = (local + origins[4] - np.array([left, top])) / 2
    np.testing.assert_allclose(result[0][0], target, atol=1.6)


@pytest.mark.parametrize("bad_matrix", [None, [[1], [], [1]], [[0.] * 3] * 3])
def test_planar_cache_reconstructs_projection_from_saved_viewport(tmp_path: Path, bad_matrix) -> None:
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    config, expected = cache.max_zoom_rectification()
    meta = {"stitch_mode": "planar_grid", "zoom": "max", "rectify": config.to_dict(), "H_rect": bad_matrix}
    restored, plane = IslandPanoramaCache.from_memory(np.zeros((64, 64, 3), np.uint8), meta, cache_dir=tmp_path)
    np.testing.assert_allclose(plane, expected, atol=.01)
    strip, valid = restored._prep_strip_scaled(np.zeros((720, 1280, 3), np.uint8), return_mask=True)
    assert valid is not None and valid.shape == strip.shape[:2]
    assert not valid.all() and valid.mean() > .9


def test_connected_rows_with_only_one_shared_overlap_are_rejected(tmp_path: Path) -> None:
    frames, cells, rect, _ = _sweep(tmp_path)
    # All seven images align individually, but the bottom row has no independent cross-check.
    with pytest.raises(GridAlignmentError, match="跨列重叠不足"):
        stitch_zoom_grid(frames[:7], cells[:7], rect, step=(440, 215), scale=1., canvas_limit=(2200, 960))


def test_conflicting_high_score_is_not_a_verified_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from maapetit.agent.navigation import _panorama_planar as planar

    frames, cells, rect, origins = _sweep(tmp_path)
    edges = [
        (i, j, origins[j][0] - origins[i][0], origins[j][1] - origins[i][1], 1.)
        for i, (r, c) in enumerate(cells) for j, cell in enumerate(cells)
        if cell in ((r + 1, c), (r, c + 1))
    ]
    # Isolate graph validation from the patch matcher. Inject an attractive false peak.
    corrupted = [(i, j, 118. if (i, j) == (4, 3) else dx, dy, 1.) for i, j, dx, dy, _ in edges]
    assert any(dx == 118. for _, _, dx, _, _ in corrupted)
    monkeypatch.setattr(planar, "_measure", lambda *args: corrupted)
    _, meta = stitch_zoom_grid(frames, cells, rect, step=(440, 215), scale=1., canvas_limit=(2200, 960))
    assert meta["valid_edge_count"] == len(edges) - 1
    transforms = meta["tile_transforms"]
    assert transforms["3"][0][2] - transforms["4"][0][2] == pytest.approx(440, abs=1)


def test_broken_grid_and_blank_overlap_are_not_publishable() -> None:
    blank = np.full((286, 640, 3), 150, np.uint8)
    cells = [(r, c) for r in range(2) for c in range(3)]
    for invalid in (cells, cells[:-1], [*cells[:-1], cells[0]], [(r*2, c) for r, c in cells]):
        with pytest.raises(GridAlignmentError):
            stitch_zoom_grid([blank]*6, invalid, np.eye(3), step=(248, 142), scale=1., canvas_limit=(1800, 1200))


def test_half_open_crop_moves_mask_tile_and_origin_together() -> None:
    source = np.zeros((240, 320, 3), np.uint8)
    source[20:220, 40:280] = (132, 221, 144)
    mask = source[:, :, 0] > 0
    geometry = {"scale": 1., "tile_w": 96, "tile_h": 60, "origin_px": [56., 48.],
                "tile_transforms": {"0": [[1., 0., 56.], [0., 1., 48.]]}}
    cropped, valid = prepare_scan_canvas(source, geometry, None, valid_mask=mask, max_dim=160)
    assert valid is not None and np.all(valid)
    assert cropped.shape[:2] == valid.shape == (100, 120)
    assert geometry["tile_w"] == 48 and geometry["scale"] == .5
    assert geometry["origin_px"] == [8., 14.]
    assert geometry["tile_transforms"]["0"] == [[1., 0., 8.], [0., 1., 14.]]
    affine = np.array([[1.2, -.1, 2.], [0., .8, 5.]])
    geometry["walkable_bounds"] = [0., 0., 120., 100.]
    adjust_scan_geometry(geometry, affine)
    assert geometry["walkable_bounds"] == pytest.approx([-8., 5., 146., 85.])
    matrix = np.asarray(geometry["tile_transforms"]["0"])
    np.testing.assert_allclose(matrix @ [20, 18, 1], affine @ [28, 32, 1])
    np.testing.assert_allclose(geometry["origin_px"], matrix[:, 2])
    assert largest_valid_rect(np.zeros((12, 12), np.uint8)) == (0, 0, 0, 0)


def test_flat_import_uses_the_same_exclusive_corner() -> None:
    frame = np.zeros((200, 320, 3), np.uint8)
    frame[32:174, 42:268] = 120
    cache = SimpleNamespace(pano_bgr=frame, meta={})
    cache._set_pano_images = lambda img: setattr(cache, "pano_bgr", img)
    assert not rectify_flat_pano(cache)
    assert cache.pano_bgr.shape[:2] == (142, 226)
    assert cache.meta["canvas_w"] == 226 and cache.meta["canvas_h"] == 142


def test_highlight_compensation_keeps_snow_and_sand_distinct() -> None:
    samples = np.array([[[120, 210, 231], [201, 235, 245], [30, 45, 51]]], np.uint8)
    bright = _apply_gain(samples, np.full((1, 3), 1.7, np.float32), protect_highlights=True)
    assert np.all(bright >= samples) and bright.max() < 255
    np.testing.assert_allclose(bright[0, 0] / bright[0, 0, 2], samples[0, 0] / 231., atol=.01)
