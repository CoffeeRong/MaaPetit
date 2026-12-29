"""Maximum-zoom scans with a clamped return stroke and different water colours."""
from functools import partial
import json

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_planar import GridAlignmentError, displaced_return, stitch_zoom_grid
from maapetit.agent.navigation._panorama_south import _bridge_water
from maapetit.agent.navigation.minimap_bridge import MapBuildProgress
from maapetit.agent.navigation._panorama_sweep import (
    _shadow_at_turn, border_land_ratio, compute_outer_border_land_ratios, cropped_border_ratios, sweep_2d_grid_adaptive,
)
from maapetit.agent.navigation.bundle_stitcher import extract_features


def _texture(h: int, w: int):
    pixels = np.random.default_rng(716).integers(45, 217, (h, w, 3), np.uint8)
    return cv2.GaussianBlur(pixels, (5, 5), 1.1)


class _Camera:
    stopped = False

    def __init__(self, extension: int) -> None:
        self.x = self.y = 0
        self.width, self.height = 640, 268
        self.max_x = 3 * 240 + extension
        self.image = _texture(self.height + 3 * 128, self.width + self.max_x)
        # The north-east corner is water, the row below extends farther east.
        sea = (30, 42, 12)
        self.image[:34] = self.image[-34:] = sea
        self.image[:, :34] = self.image[:, -34:] = sea
        self.image[:self.height, self.width + 720 - 34:] = sea
        self.positions = [(0, 0)]

    def capture(self):
        return self.image[self.y:self.y+self.height, self.x:self.x+self.width].copy()

    def swipe(self, x0, y0, x1, y1, **kwargs):
        self.x = max(0, min(self.x + x0 - x1, self.max_x))
        self.y = max(0, min(self.y + y0 - y1, self.image.shape[0] - self.height))
        self.positions.append((self.x, self.y))
        return True


def _scan(camera: _Camera, observer=None):
    return sweep_2d_grid_adaptive(
        camera, camera.capture(), rows=4, cols=4, anchor_nw=True, half_h=120, half_v=64,
        max_rows=4, max_cols=5, crop_fn=lambda view: view, capture=camera.capture,
        unchanged_fn=np.array_equal, keep_strips=True, observer=observer,
        keep_return=partial(displaced_return, rect=np.eye(3), sx=240),
    )


def test_scan_overlay_reports_real_turns_and_closes_without_overwriting_ready(tmp_path):
    def state():
        return json.loads((tmp_path / "runtime/minimap_state.json").read_text(encoding="utf-8"))

    with MapBuildProgress(tmp_path / "islands") as progress:
        assert state()["active"] and state()["phase"] == "opening"
        tiles, *_ = _scan(_Camera(60), progress)
        before = state()
        assert before["progress"]["done"] == len(tiles) == len(before["scan"]["cells"])
        assert before["scan"]["cells"][:5] == [[0, 0], [0, 1], [0, 2], [0, 3], [1, 3]]
        progress.recapture(3, 2)
        retry = state()
        assert retry["scan"]["retry"] == [3, 2] and retry["scan"]["attempts"] == 1
        assert retry["progress"] == before["progress"]
        progress.stitching()
        assert state()["phase"] == "stitching" and state()["scan"]["retry"] is None
        progress.ready("home", {"tile_px": 16, "map_revision": "new"}, 320, 480, [], 2)
    assert not state()["active"] and state()["phase"] == "ready" and state()["map_revision"] == "new"
    assert state()["scan"]["id"] == before["scan"]["id"]
    assert state()["scan"]["cells"] == before["scan"]["cells"]
    assert state()["scan"]["retry"] is None and state()["scan"]["attempts"] == 1
    with pytest.raises(RuntimeError), MapBuildProgress(tmp_path / "islands") as other:
        assert state()["scan"]["id"] != before["scan"]["id"] and state()["progress"]["done"] == 0
        raise RuntimeError("cancelled")
    assert not state()["active"] and state()["phase"] == "interrupted"


def test_scan_rejection_preserves_stage_mode_and_elapsed_time(tmp_path):
    now = 5.
    with MapBuildProgress(tmp_path / "islands", "flat_cache", clock=lambda: now) as progress:
        now += 2
        progress.captured(0, 0)
        now += 1
        progress.captured(-1, 0)
        progress.stitching()
        now += 4
        progress.failed("stitch_failed")
    end = json.loads((tmp_path / "runtime/minimap_state.json").read_text("utf-8"))
    assert not end["active"] and end["phase"] == "failed"
    assert end["scan"] == dict(id=progress.scan_id, mode="flat_cache", cells=[[0, 0], [-1, 0]],
                               stage="stitching", attempts=0, retry=None, size=None,
                               elapsed_ms=7000, stage_ms=4000, reason="stitch_failed")


def test_clamped_east_step_keeps_the_new_return_view_and_matches_staggered_rows():
    camera = _Camera(60)
    tiles, signs, cells, rows, cols, _, reason = _scan(camera)
    assert (rows, cols, reason) == (4, 5, "ocean_reached")
    assert camera.positions[4:8] == [(720, 128), (780, 128), (540, 128), (300, 128)]
    assert len(tiles) == len(set(cells)) == len(signs) + 1 == 20
    ratios = compute_outer_border_land_ratios(tiles, cells, lambda frame: frame, planar=True)
    assert ratios["top"] == ratios["bottom"] == 0.
    image, meta = stitch_zoom_grid(tiles, cells, np.eye(3), step=(240, 128), scale=1., canvas_limit=(1500, 700))
    quality = meta["stitch_quality"]
    assert quality["row_support"] == [4, 5, 5]
    assert not (image.max(axis=2) <= 6).any()
    left, top, *_ = quality["crop_xyxy"]
    transforms = meta["tile_transforms"]
    for i, (x, y) in enumerate(camera.positions):
        np.testing.assert_allclose(np.array(transforms[str(i)])[:, 2], [x-left, y-top], atol=1)
    # Removing the return leaves a 420 px hole between origins. A wider
    # vertical search must never waive the horizontal-spacing check.
    with pytest.raises(GridAlignmentError):
        stitch_zoom_grid(tiles[:6]+tiles[7:], cells[:6]+cells[7:], np.eye(3),
                         step=(240, 128), scale=1., canvas_limit=(1500, 700))


def test_full_return_is_not_saved_twice_or_counted_as_an_extra_column():
    camera = _Camera(240)
    tiles, _, cells, _, cols, _, _ = _scan(camera)
    assert camera.positions.count((720, 128)) == 2
    assert cols == 5 and len(tiles) == len(set(cells)) == 19
    assert sum(np.array_equal(t, tiles[4]) for t in tiles) == 1


@pytest.mark.parametrize("staggered", [False, True])
def test_false_horizontal_peak_cannot_override_independent_evidence(monkeypatch, staggered):
    from maapetit.agent.navigation import _panorama_planar as planar

    world = _texture(396, 1420)
    north = [0, 240, 480, 720, 780] if staggered else [0, 240, 480, 720]
    south = [0, 60, 300, 540, 780] if staggered else north
    cells = [(0, i) for i in range(len(north))] + [(1, i) for i in reversed(range(len(south)))]
    tiles = []
    for r, c in cells:
        x = (north, south)[r][c]
        tiles.append(world[r*128:r*128+268, x:x+640])
    original = planar._horizontal
    suspect = extract_features(tiles[len(north)+1])

    def ambiguous(left, *args):
        # A false short step spoils all estimates from the eastern turn.
        return (30., 0., .84) if np.array_equal(left, suspect) else original(left, *args)

    monkeypatch.setattr(planar, "_horizontal", ambiguous)
    _, meta = stitch_zoom_grid(tiles, cells, np.eye(3), step=(240, 128), scale=1., canvas_limit=(1500, 500))
    assert meta["stitch_quality"]["row_support"] == [len(north)]
    assert meta["valid_edge_count"] == 3 * len(north) - 3
    for index, x in enumerate(north + south[::-1]):
        left = meta["stitch_quality"]["crop_xyxy"][0]
        assert meta["tile_transforms"][str(index)][0][2] + left == pytest.approx(x, abs=1.)


def test_returns_are_directional_and_require_real_texture():
    image = _texture(268, 820)
    first, east = image[:, :640], image[:, 180:]
    displaced = partial(displaced_return, rect=np.eye(3), sx=240)
    assert displaced(first, east, 1) and displaced(east, first, -1)
    assert not displaced(first, east, -1)
    assert not displaced(first, image[:, 15:655], 1)
    assert not displaced(np.full_like(first, 50), np.full_like(east, 65), 1)


def test_green_shallows_need_connected_sea_and_do_not_stop_the_scan():
    coast = np.full((180, 450, 3), (90, 149, 57), np.uint8)
    coast[:, :70] = (143, 145, 52)
    coast[:, 370:] = (80, 160, 100)  # grass
    # No sea seed in the eastern section. Isolated green must stay land.
    assert border_land_ratio(coast, "right") == 1.
    assert border_land_ratio(coast, "bottom") > .75
    published = cropped_border_ratios(coast, 1, 1, 1.)
    assert .15 < published["bottom"] < .2
    assert published["right"] == 1.
    assert published["left"] == 0.
    assert border_land_ratio(np.full_like(coast, (30, 42, 12)), "right") == 0.


@pytest.mark.parametrize("side", ["left", "right"])
def test_shadow_needs_connected_light_and_a_real_pan(side):
    sea, shade, grass = (143, 145, 52), (23, 38, 11), (61, 147, 92)
    field = _texture(396, 640)
    field[:, -96:] = sea
    field[268:, -40:] = shade
    if side == "left":
        field = field[:, ::-1].copy()
    upper, lower = field[:268].copy(), field[128:].copy()
    assert border_land_ratio(lower, side) > .4
    assert _shadow_at_turn(upper, lower, side, 28, 128, .12)
    assert not _shadow_at_turn(np.roll(upper, 25, axis=1), lower, side, 28, 128, .12)
    assert not _shadow_at_turn(np.full_like(upper, sea), lower, side, 28, 128, .12)
    edge = np.s_[:96] if side == "left" else np.s_[-96:]
    lower[:, edge] = shade  # same dark colour, isolated from any brighter water
    assert not _shadow_at_turn(upper, lower, side, 28, 128, .12)
    lower[:, edge] = sea
    lower[-115:, edge] = grass
    assert not _shadow_at_turn(upper, lower, side, 28, 128, .12)


def test_post_crop_shore_is_connected_before_taking_the_worst_section():
    coast = np.full((480, 580, 3), (143, 145, 52), np.uint8)
    coast[120:360, -60:] = (90, 149, 57)
    assert border_land_ratio(coast[120:240], "right", continuous_shore=True) == 1.
    assert cropped_border_ratios(coast, 4, 4, 1.)["right"] == 0.
    coast[123:237, -60:] = (80, 160, 100)
    assert cropped_border_ratios(coast, 4, 4, 1.)["right"] > .9


def test_a_verified_dark_corner_does_not_add_a_short_return_step():
    camera = _Camera(60)
    end = camera.width + 720
    camera.image[:, end-96:] = (143, 145, 52)
    camera.image[camera.height:, end-38:end] = (23, 38, 11)
    # The lower rows still have real coast, so an eastward extension remains possible.
    camera.image[camera.height+128:, end-80:end] = (80, 160, 100)
    _scan(camera)
    assert camera.positions[4:6] == [(720, 128), (480, 128)]
    assert (780, 256) in camera.positions


def test_only_a_known_menu_gap_with_water_on_both_sides_can_be_filled():
    image = np.full((60, 200, 3), (143, 145, 52), np.uint8)
    valid = np.ones(image.shape[:2], dtype=bool)
    valid[12:35, :42] = False
    valid[12:35, 120:] = False
    tab = ~valid
    tab[20, 4:8] = False  # data missing outside the projected HUD
    image[35:, :4] = (134, 141, 50)
    image[35, 8:12] = (40, 142, 218)  # actual pier at the first visible row
    image[11, 12:16] = (80, 160, 100)  # land
    valid[35:, 16:20] = False  # missing lower bracket
    image[35, 20:24] = (190, 132, 45)  # incompatible exposure
    image[~valid] = 0
    before = image.copy()
    filled = _bridge_water(image, valid, tab)
    assert filled[12:35, :4].all() and filled[12:35, 24:42].all()
    assert not filled[:, 4:24].any() and not filled[:, 42:].any()
    assert np.array_equal(image[~filled], before[~filled])
    assert np.all(image[filled].max(1) > 6)
    assert valid[filled].all()


@pytest.mark.parametrize("width,horizontal,vertical", [(1120, 340, 160), (1400, 300, 140), (1120, 460, 220)])
def test_scan_presets_keep_map_pixels_and_record_measured_overlap(width, horizontal, vertical):
    camera = _Camera(0)
    camera.width, camera.height = width, 398
    camera.max_x = 3 * horizontal
    camera.image = _texture(398 + 3 * vertical, width + camera.max_x)
    camera.image[:36] = camera.image[-36:] = (30, 42, 12)
    camera.image[:, :36] = camera.image[:, -36:] = (30, 42, 12)
    def capture():
        frame = np.full((720, width + 160, 3), 211, dtype=np.uint8)
        frame[72:470, 80:-80] = camera.capture()
        return frame

    tiles, _, coords, rows, cols, _, _ = sweep_2d_grid_adaptive(
        camera, capture(), rows=4, cols=4, anchor_nw=True, half_h=horizontal//2, half_v=vertical//2,
        max_rows=4, max_cols=4, crop_fn=lambda f: f[72:470, 80:-80], capture=capture,
        unchanged_fn=np.array_equal, keep_strips=True, settle_ms=350,
    )
    assert rows == cols == 4 and len(tiles) == 16
    for tile, (x, y) in zip(tiles, camera.positions):
        assert np.array_equal(tile, camera.image[y:y+398, x:x+width])
    _, meta = stitch_zoom_grid(tiles, coords, np.eye(3), step=(horizontal, vertical),
                               scale=1., canvas_limit=(4096, 2048))
    q = meta["stitch_quality"]
    assert q["horizontal_overlap"] == pytest.approx(1-horizontal/width, abs=.002)
    assert q["vertical_overlap"] == pytest.approx(1-vertical/398, abs=.003)
    assert q["before_south_xyxy"] == q["crop_xyxy"]
    assert len(q["offsets_px"]) == len(tiles)
