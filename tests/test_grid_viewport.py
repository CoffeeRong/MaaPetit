"""A gridded scan is displayed on square cells, but the camera still sees perspective."""
import math
import tracemalloc

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._panorama_reg import _highpass_map_feature
from maapetit.agent.navigation.flat_map import ChunkGrid, rectify_to_square_chunks
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache


@pytest.mark.parametrize("size", [(0, 9), (1, 7), (23, 37), (24, 32), (130, 187), (391, 451)])
@pytest.mark.parametrize("color, floating", [(False, False), (True, False), (False, True)])
def test_map_features_match_the_log_contrast_formula_on_read_only_strips(size, color, floating):
    h, w = size
    rng = np.random.default_rng(71)
    raw = rng.integers(0, 256, (h, 2*w), dtype=np.uint8)
    raw[:, :w] = 0
    strip = raw[:, ::2]
    if color:
        strip = np.stack((strip, raw[:, 1::2], strip[:, ::-1]), axis=2)
    elif floating:
        strip = strip.astype(np.float32) - 15.
    strip.setflags(write=False)
    expected = np.empty(size, np.float32)
    if h:
        gray = (cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY) if color else strip).astype(np.float32)
        smooth = cv2.GaussianBlur(gray, (0, 0), sigmaX=.8) if min(h, w) >= 24 else gray
        logarithm = np.log(np.maximum(smooth, 0.) + 10.)
        sigma = max(7., min(28., min(h, w) * .09))
        signal = logarithm - cv2.GaussianBlur(logarithm, (0, 0), sigmaX=sigma, borderType=cv2.BORDER_REFLECT101)
        expected = signal / max(float(signal.std()), .04)
    for as_byte in (True, False):
        feature = _highpass_map_feature(strip, as_uint8=as_byte)
        target = np.clip(128. + expected * 38., 0., 255.).astype(np.uint8) if as_byte else expected
        np.testing.assert_array_equal(feature, target, strict=True)
        assert feature.flags.writeable and not np.shares_memory(feature, strip)


def _peak_bytes(measure):
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        start = tracemalloc.get_traced_memory()[0]
        result = measure()
        return result, tracemalloc.get_traced_memory()[1] - start
    finally:
        if not tracing:
            tracemalloc.stop()


@pytest.mark.parametrize("as_byte", [False, True])
def test_map_feature_peak_stays_below_three_float_planes(as_byte):
    pixels = np.random.default_rng(17).integers(0, 256, (600, 900), dtype=np.uint8)
    result, peak = _peak_bytes(lambda: _highpass_map_feature(pixels, as_uint8=as_byte))
    assert result.shape == pixels.shape
    # Includes the result and NumPy reduction workspace. Native library
    # scratch that Python cannot measure is covered by the process replay.
    assert peak < 3 * pixels.size * np.dtype(np.float32).itemsize


@pytest.mark.parametrize("shape", [(720, 1280), (720, 1280, 3)])
def test_loaded_panorama_owns_just_one_new_grayscale_image(tmp_path, shape):
    pixels = np.full(shape, 86, np.uint8)
    (cache, _), peak = _peak_bytes(lambda: IslandPanoramaCache.from_memory(pixels, {}, cache_dir=tmp_path))
    pixels[:] = 0
    assert np.all(cache.pano_gray == 86)
    assert peak < 2 * cache.pano_gray.nbytes


def scene(seed, slope, *, duplicate=False, plain=False, center=(640., 319.), scale=1.):
    rng = np.random.default_rng(seed)
    # The measured lines are intentionally not exactly equidistant.
    dx, dy = 196, 172
    width, height = dx * 8, dy * 6
    native = rng.integers(25, 215, (height // 6, width // 6), dtype=np.uint8)
    native = cv2.resize(native, (width, height), interpolation=cv2.INTER_CUBIC)
    if plain:
        native[:] = 142
    if duplicate:
        native = np.tile(native, (1, 2))
    xs = np.arange(9) * dx + [0, -2, 5, 9, -6, 4, 0, 2, 0]
    if duplicate:
        xs = np.r_[xs, xs[1:] + width]
    ys = np.arange(7) * dy + [0, 3, -4, 7, 2, -6, 0]
    grid = ChunkGrid(tuple(xs * scale), tuple(ys * scale), dx * scale, dy * scale)
    bgr = cv2.cvtColor(native, cv2.COLOR_GRAY2BGR)
    scaled = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    rendered, _ = rectify_to_square_chunks(scaled, grid, cell_px=16)

    origin = np.array([width * .52, height * .46])

    def plane(x, y):
        # Analytic forward camera model, independent of matching and interpolation.
        ratio = 1. / (1. + slope * (y - center[1]))
        return origin[0] + (x - center[0]) * ratio, origin[1] + (y - center[1]) * ratio

    yy, xx = np.indices((720, 1280), dtype=np.float32)
    uv = [a.astype(np.float32) for a in plane(xx, yy)]
    frame = cv2.remap(bgr, *uv, cv2.INTER_LINEAR)
    meta = dict(stitch_mode="flat_wasd_rows", flat_rectified=True, scale=scale,
                stitch={"projection_slope": slope}, tile_px=16, chunk_grid=grid.to_dict())
    if center != (640., 319.):
        meta["camera_center"] = list(center)

    def expected(x, y):
        u, v = plane(x, y)
        return (16 * np.interp(u, xs, np.arange(len(xs)) * 16),
                16 * np.interp(v, ys, np.arange(len(ys)) * 16))

    return rendered, frame, meta, expected


def project(cache, frame, pts, hint):
    return cache.match_landmarks(frame, pts, np.eye(3), min_conf=.5,
                                 player_mask_fn=lambda _: None, hint_xy=hint, has_heading=True)


@pytest.mark.parametrize("seed, slope", [(9, .00012), (51, .00018), (117, .00024)])
@pytest.mark.parametrize("center,scale", [((640., 319.), 1.), ((566., 310.), .75), ((718., 328.), 1.)])
def test_perspective_and_each_observed_chunk_are_inverted_for_every_landmark(tmp_path, seed, slope, center, scale):
    image, frame, meta, expected = scene(seed, slope, center=center, scale=scale)
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    points = [(412., 385.), (419., 378.), (1092., 117.), (215., 410.), (640., 319.)]
    truth = [expected(*p) for p in points]
    original = frame.copy()
    for hint in (None, (22., 17.), truth[0]):
        hit = project(cache, frame, points, hint)
        assert hit and .7 <= hit[1] <= 1.
        mapped = np.asarray(hit[0])
        assert np.max(np.linalg.norm(mapped - truth, axis=1)) < 2.5
        assert math.dist(mapped[1] - mapped[0], np.subtract(truth[1], truth[0])) < .1
    np.testing.assert_array_equal(frame, original)


@pytest.mark.parametrize("mode", ["projected", "bad_height", "fold", "empty"])
def test_grid_relief_is_inverted_for_matching_and_preserves_arrow_vector(tmp_path, mode):
    from maapetit.agent.navigation._scan_relief import ScanRelief

    canvas, frame, meta, unwarped = scene(17, .00018)
    unit = meta["tile_px"]
    h, w = canvas.shape[:2]
    offsets = np.zeros((h//unit+1, w//unit+1), np.int16)
    offsets[28:49] = np.arange(21)[:, None]*3
    offsets[49:69] = np.arange(20, 0, -1)[:, None]*3
    relief = ScanRelief(offsets, unit)
    canvas = relief.warp(canvas)
    recorded = relief.describe()
    if mode == "bad_height":
        recorded.pop()
    elif mode == "fold":
        recorded[44][48] = 95
    elif mode == "empty":
        recorded = []
    meta["grid_relief_px"] = recorded
    cache, _ = IslandPanoramaCache.from_memory(canvas, meta, cache_dir=tmp_path)
    points = [(640., 319.), (645., 299.), (582., 186.)]
    result = project(cache, frame, points, None)
    if mode != "projected":
        assert result is None
        return
    assert result
    want = np.array([unwarped(*pt) for pt in points])
    arrow = want[1]-want[0]
    want[:, 1] = [relief.project(x, y) for x, y in want]
    want[1] = want[0]+arrow
    np.testing.assert_allclose(result[0], want, atol=2.)
    np.testing.assert_allclose(np.diff(result[0][:2], axis=0)[0], arrow, atol=.2)


@pytest.mark.parametrize("fault", ["slope", "nan", "center", "offscreen", "masked", "sparse", "wrong_unit"])
def test_invalid_camera_and_insufficient_visible_texture_are_not_fixes(tmp_path, fault):
    image, frame, meta, expected = scene(17, .00018)
    if fault == "slope":
        meta["stitch"]["projection_slope"] = -.001
    if fault == "nan":
        meta["stitch"]["projection_slope"] = float("nan")
    if fault == "center":
        meta["camera_center"] = [1e7, 3.]
    if fault == "wrong_unit":
        meta["tile_px"] = 64
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    point = (-12., 374.) if fault == "offscreen" else (640., 319.)

    def mask(view):
        m = np.zeros(view.shape[:2], np.uint8)
        if fault in ("masked", "sparse"):
            m[:] = 255
            if fault == "sparse":
                m[120:150, 600:700] = 0
        return m

    assert cache.match_landmarks(frame, [point], np.eye(3), min_conf=.5, player_mask_fn=mask,
                                 hint_xy=expected(640., 319.)) is None


@pytest.mark.parametrize("fault", ["twin", "empty", "foreign", "nonfinite", "inverted", "absurd", "shape"])
def test_a_hint_cannot_license_a_false_or_unverifiable_grid_fix(tmp_path, fault):
    image, frame, meta, expected = scene(37, .00018, duplicate=fault == "twin", plain=fault == "empty")
    if fault == "foreign":
        frame = scene(91, .00018)[1]
    elif fault == "nonfinite":
        meta["chunk_grid"]["y_lines"][2] = float("nan")
    elif fault == "inverted":
        meta["chunk_grid"]["x_lines"][2] = 0.
    elif fault == "absurd":
        meta["chunk_grid"]["x_lines"][-1] = 1e9
    elif fault == "shape":
        image = image[:-1]
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    assert project(cache, frame, [(640., 319.)], expected(640., 319.)) is None


def test_changing_the_panorama_discards_prepared_grid_features(tmp_path):
    image, frame, meta, expected = scene(13, .00018)
    other, new_frame, _, _ = scene(14, .00018)
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    hint = expected(640., 319.)
    assert project(cache, frame, [(640., 319.)], hint)
    cache._set_pano_images(other)
    assert project(cache, frame, [(640., 319.)], hint) is None
    assert project(cache, new_frame, [(640., 319.)], hint)


@pytest.mark.parametrize("center", [(640., 319.), (582., 310.)])
def test_grid_view_and_directed_reprobe_use_the_same_units_as_the_player(tmp_path, center):
    image, frame, meta, expected = scene(81, .00018, center=center)
    meta.update(tile_w=1068, tile_h=472)
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    foot = 412., 350.
    pose = cache.locate_pose(frame, player_frame_xy=foot)
    assert pose.confidence >= .70 and math.dist((pose.x, pose.y), expected(*foot)) < 2.5
    ok, x, y, confidence = cache.match_frame(frame, min_conf=.50)
    assert ok and confidence >= .70
    left, top, w, h = cache.viewport_roi
    target = expected(left + w/2, top + h/2)
    delta, window = cache.reprobe_geometry(target, (x, y))
    assert math.hypot(*delta) < 2.5
    assert window == (w, h)


@pytest.mark.parametrize("scene_type", ["unique", "identical", "wrong_hint", "missing", "foreign", "occlusion"])
def test_registered_high_resolution_scans_need_unique_visible_landmarks(tmp_path, scene_type):
    from maapetit.agent.navigation.scan_alignment import ScanAlignment

    rng = np.random.default_rng(82)
    texture = rng.integers(45, 180, (150, 285), dtype=np.uint8)
    plane = cv2.resize(texture, (1710, 900), interpolation=cv2.INTER_CUBIC)
    frame = cv2.cvtColor(plane[91:811, 217:1497], cv2.COLOR_GRAY2BGR)
    hint = (857., 410.)
    if scene_type == "identical":
        plane = np.tile(plane, (1, 2))
    if scene_type == "wrong_hint":
        hint = (20., 40.)
    if scene_type == "foreign":
        plane = np.flipud(plane)
    if scene_type == "missing":
        plane[120:710, 200:1600] = 0
    image = cv2.cvtColor(plane, cv2.COLOR_GRAY2BGR)
    size = plane.shape[::-1]
    geometry = ScanAlignment(np.eye(2, 3), size, size, .95, 16)
    meta = dict(stitch_mode="planar_grid", zoom="max", scan_alignment=geometry.describe(),
                H_rect=np.eye(3).tolist(), tile_px=16, scale=1.)
    cache, _ = IslandPanoramaCache.from_memory(image, meta, cache_dir=tmp_path)
    if scene_type == "occlusion":
        frame[160:415, 480:681] = 110
    hit = project(cache, frame, [(640., 319.), (649., 321.)], hint)
    if scene_type in ("unique", "wrong_hint", "occlusion"):
        assert hit and hit[1] >= .70
        assert math.dist(hit[0][0], (857., 410.)) < 1.
    else:
        assert hit is None


@pytest.mark.parametrize("offset", [(83.25, 67.75), (181.6, 63.65), (75.49, 43.52)])
def test_translation_does_not_round_to_a_different_side_of_a_cell_boundary(offset):
    from maapetit.agent.navigation._viewport_match import PlaneSearch

    raw = np.random.default_rng(289).integers(85, 195, (128, 189), dtype=np.uint8)
    pano = cv2.resize(raw, (1134, 768), interpolation=cv2.INTER_CUBIC)
    y, x = np.indices((400, 660), dtype=np.float32)
    frame = cv2.remap(pano, x + offset[0], y + offset[1], cv2.INTER_LINEAR)
    hit = PlaneSearch(pano).locate(frame, None, None, .7)
    assert hit and math.dist(hit[:2], offset) < .12


@pytest.mark.parametrize("unit", [4, 8, 16, 32])
@pytest.mark.parametrize("edges", [False, True])
def test_grid_resampling_keeps_each_observed_pixel_and_every_hole(unit, edges):
    rng = np.random.default_rng(126)
    source = rng.integers(15, 235, (590, 995, 3), dtype=np.uint8)
    mask = np.full(source.shape[:2], 255, np.uint8)
    mask[128:213, 398:462] = 0
    xs = [-19.5 if edges else 3., 267.75, 510., 761.25, 1025.5 if edges else 991.]
    ys = [-11. if edges else 1., 195.25, 390., 615. if edges else 584.]
    grid = ChunkGrid(tuple(xs), tuple(ys), 246., 196.)
    # Independent, unbatched oracle. Invalid pixels may be blended for display
    # but must never become observations at the border or across a band seam.
    width, height = grid.rectified_size(unit)
    def axis(extent, knots):
        return np.interp(np.arange(extent), np.arange(len(knots))*16*unit, knots).astype(np.float32)
    u, v = np.meshgrid(axis(width, xs), axis(height, ys))
    expected = cv2.remap(source, u, v, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    observed = (cv2.remap(mask, u, v, cv2.INTER_NEAREST) > 0) & (u >= 0) & (v >= 0) & (u <= 994) & (v <= 589)
    image, valid = rectify_to_square_chunks(source, grid, cell_px=unit, valid_mask=mask)
    np.testing.assert_array_equal(valid, observed.astype(np.uint8)*255)
    np.testing.assert_array_equal(image[observed], expected[observed])


@pytest.mark.parametrize("unit", [6, 10, 16, 32])
@pytest.mark.parametrize("tail", [-1, 0, 7])
def test_grid_mask_matches_full_image_even_at_intersections_and_cropped_edges(unit, tail):
    from maapetit.agent.navigation.flat_map import mask_chunk_lines

    side = unit * 16
    h, w = 2 * side + tail, 3 * side - tail
    rng = np.random.default_rng(unit)
    image = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    valid = rng.random((h, w)) > .1
    prior = valid.copy()
    b, g, r = image.astype(np.float32).transpose(2, 0, 1)
    excess = g + .45 * r - 1.45 * b
    green = (excess - cv2.GaussianBlur(excess, (0, 0), 9.) > 8) & (g > b+6) & (g > r+4)
    y, x = np.ogrid[:h, :w]
    band = max(4, round(.45 * unit))
    vertical = np.logical_or.reduce([abs(x-i) <= band for i in range(0, w+1, side)])
    horizontal = np.logical_or.reduce([abs(y-i) <= band for i in range(0, h+1, side)])
    hidden = cv2.dilate((green & (vertical | horizontal)).astype(np.uint8), np.ones((5, 5), np.uint8))
    image.setflags(write=False)
    mask_chunk_lines(image, valid, unit)
    np.testing.assert_array_equal(valid, prior & (hidden == 0))


def test_tree_detection_never_blurs_an_entire_high_resolution_grid(monkeypatch):
    from maapetit.agent.navigation.map_objects import ClassicalVoxelObjectDetector

    image = np.full((1024, 1536, 3), 90, np.uint8)
    image[::512] = image[:, ::512] = (0, 220, 0)
    blur = cv2.GaussianBlur

    def bounded(plane, *args, **kwargs):
        assert plane.shape[:2] != image.shape[:2]
        return blur(plane, *args, **kwargs)

    monkeypatch.setattr(cv2, "GaussianBlur", bounded)
    result = ClassicalVoxelObjectDetector().detect(image, meta={"flat_rectified": True, "tile_px": 32})
    assert not result.trees and not result.buildings
