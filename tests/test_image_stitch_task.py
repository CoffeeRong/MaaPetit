"""The two image export modes must finish before any island or player lookup."""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from maapetit.agent.action import island_map as task
from tests.test_bundle_stitcher_bpp import _FakeScrollMapRuntime, _make_textured_island


@pytest.fixture
def camera(monkeypatch):
    for name in ("try_flat_map_source", "run_safe_auto_calibration", "_probe_game_cache_world",
                 "load_player_name", "locate_player_on_pano_detailed", "_save_island_artifacts",
                 "read_planet_name", "ClassicalVoxelObjectDetector"):
        monkeypatch.setattr(task, name, Mock(side_effect=AssertionError(name)))
    runtime = _FakeScrollMapRuntime(_make_textured_island(1900, 1260, seed=57), client_size=(1600, 900))
    runtime.frame_viewport = SimpleNamespace(frame_size=(1280, 720), content_size=(1280, 720))
    return runtime


def scan(camera, folder, source, session=None):
    return task.run_island_map_init(
        camera, cache_root=folder, map_source=source, run_calibration=True,
        map_session=session or SimpleNamespace(open=lambda *_: nullcontext(camera.capture()), is_visible=lambda *a, **kw: True),
        export_diagnostic=False, flat_map_dir="unused", game_cache_root="unused",
    )


def assert_masked_png(path, quality):
    pixels = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    assert pixels.shape[2] == 4
    hidden = pixels[:, :, 3] == 0
    assert np.count_nonzero(hidden) == quality["transparent_pixels"] > 0
    assert not np.any(pixels[hidden])  # Even readers ignoring alpha cannot recover hidden RGB.
    return pixels


@pytest.mark.parametrize("source", ["stitch_hd", "stitch_flat"])
@pytest.mark.parametrize("field", ["game", "capture", "content"])
@pytest.mark.parametrize("size", [(1600, 901), (1599, 900)])
def test_game_capture_and_actual_content_must_each_be_16_9(tmp_path, camera, source, field, size):
    if field == "game":
        camera.controller.resolution = size
    if field == "capture":
        camera.frame_viewport.frame_size = size
    if field == "content":
        camera.frame_viewport.content_size = size
    session = Mock()
    session.open.side_effect = AssertionError("map input before the geometry check")
    result = scan(camera, tmp_path, source, session)
    assert not result.succeeded and result.reason == "MapResolutionUnsupported"
    assert not list(tmp_path.iterdir()) and not camera.zoom_clicks


def test_no_grid_no_avatar_no_overwrite_even_when_the_picture_is_repeated(tmp_path, camera):
    old = tmp_path / "previous" / "grid.npz"
    old.parent.mkdir()
    old.write_bytes(b"do not replace")
    outputs = set()
    for _ in range(2):
        result = scan(camera, tmp_path, "stitch_flat")
        assert result.succeeded and result.reason == "stitched"
        assert not result.island_id and not result.calibrated
        path = Path(result.diagnostic_path)
        assert path.is_relative_to(tmp_path) and path.name == "map.png"
        assert set(f.name for f in path.parent.iterdir()) == {"map.png", "manifest.json"}
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1)
        assert image.shape[1] > 1280 and image.shape[0] > 720
        info = json.loads(path.with_name("manifest.json").read_text("utf-8"))
        assert info["game"] == [1600, 900] and info["capture"] == [1280, 720]
        assert info["size"] == [image.shape[1], image.shape[0]]
        assert info["source"] == "stitch_flat"
        assert len(info["quality"]["turns"]) >= 1
        assert_masked_png(path, info["quality"])
        outputs.add(path)
    assert len(outputs) == 2 and all(p.is_file() for p in outputs)
    assert old.read_bytes() == b"do not replace"
    assert not list(tmp_path.rglob("pano_meta.json")) and list(tmp_path.rglob("grid.npz")) == [old]


@pytest.mark.parametrize("source", ["stitch_hd", "stitch_flat"])
def test_early_close_is_not_a_publishable_scan(tmp_path, camera, source):
    session = SimpleNamespace(open=lambda *_: nullcontext(None))
    result = scan(camera, tmp_path, source, session)
    assert not result.succeeded and not list(tmp_path.iterdir())
    assert not camera.zoom_clicks


def test_original_panorama_still_exits_when_the_map_closes(tmp_path, camera):
    from maapetit.agent.navigation.map_panorama import IslandPanoramaCache

    camera.swipe = Mock(return_value=True)
    visible = Mock(return_value=False)
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    assert not cache.build_2d_grid_from_open_map(
        camera, camera.capture(), anchor_nw=False, auto_expand=True, is_map_visible_fn=visible,
    )
    camera.swipe.assert_called_once()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("source", ["stitch_hd", "stitch_flat"])
def test_changed_resolution_after_open_cannot_start_zoom(tmp_path, camera, source):
    def open_map(runtime):
        runtime.controller.resolution = (1600, 1000)
        return nullcontext(runtime.capture())

    session = SimpleNamespace(open=open_map, is_visible=lambda *args, **kw: True)
    result = scan(camera, tmp_path, source, session)
    assert not result.succeeded and result.reason == "MapResolutionUnsupported"
    assert not camera.zoom_clicks and not list(tmp_path.iterdir())


def test_hd_export_closes_the_map_before_composition(tmp_path, camera):
    from contextlib import contextmanager

    from maapetit.agent.navigation.map_rectify import build_trapezoid_homography
    from tests._map_hud import draw_zoom

    x = y = 100
    width, height = 1120, 398
    world = _make_textured_island(width + 1020, height + 480, seed=31)
    world[:44] = world[-44:] = (30, 42, 12)
    world[:, :44] = world[:, -44:] = (30, 42, 12)
    half = .00018 * (height - 1) / 2
    rect = build_trapezoid_homography(
        width, height, (1-half)/(1+half), 550/(width-1), normalize_aspect=False,
    )
    closed = False

    def capture():
        assert not closed
        frame = np.full((720, 1280, 3), 50, np.uint8)
        frame[72:470, 90:1210] = cv2.warpPerspective(
            world[y:y+height, x:x+width], rect, (width, height),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE,
        )
        draw_zoom(frame, min(camera.zoom_clicks, 7))
        return frame

    def swipe(x0, y0, x1, y1, **kwargs):
        nonlocal x, y
        assert not closed
        x = max(0, min(x+x0-x1, 1020))
        y = max(0, min(y+y0-y1, 480))
        return True

    @contextmanager
    def open_map(_):
        nonlocal closed
        yield capture()
        closed = True
        assert not list(tmp_path.iterdir())

    camera.capture, camera.swipe = capture, swipe
    session = SimpleNamespace(open=open_map, is_visible=lambda *args, **kw: not closed)
    result = scan(camera, tmp_path, "stitch_hd", session)
    assert closed and result.succeeded
    path = Path(result.diagnostic_path)
    info = json.loads(path.with_name("manifest.json").read_text("utf-8"))
    assert info["source"] == "stitch_hd"
    assert info["sha256"] == sha256(path.read_bytes()).hexdigest()
    assert info["quality"]["tile_count"] == 16
    # Report the winning alignment and the edges of the image actually
    # published, separately from the edges used to stop the camera.
    quality = info["quality"]
    assert set(quality["cropped_border"]) == set(quality["border"]) == {"left", "right", "top", "bottom"}
    assert all(0 <= ratio <= 1 for ratio in quality["cropped_border"].values())
    assert sum("拼接第" in line for line in camera.logs) == len(quality["fit_rounds"]) > 0
    assert sum("高清拼图裁切后" in line for line in camera.logs) == 1
    assert_masked_png(path, info["quality"])
    assert all(actual >= .9 * expected for actual, expected in zip(info["size"], world.shape[1::-1]))
    assert not list(tmp_path.rglob("*.npz"))


def test_projected_uid_masks_reject_interpolation_without_erasing_original_views(monkeypatch):
    from maapetit.agent.navigation import bundle_stitcher as bundle
    from maapetit.agent.navigation.map_panorama import PANO_VIEWPORT_ROI
    from maapetit.agent.navigation.stitch import visibility

    mask = visibility.uid_mask(PANO_VIEWPORT_ROI)
    assert mask[148-72, 96-90] == 255 and mask[-1, -1] == 0
    assert visibility.uid_mask((1100, 660, 180, 60))[-1, -1] == 255
    # A cubic warp can carry private colors across the boundary. The mask
    # must cover its entire kernel even when the output is no longer 1:1.
    tile = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
    for slope in (0., .00018):
        monkeypatch.setattr(bundle.GridObservations, "estimate", lambda *args: (550., slope))
        images, _, _, _, projected = bundle._rectified_planes([tile], None, None, mask)
        canvas, visible, extent = visibility.compose(images, [(0, 0)], [[0]], [], valid=None, private=projected)
        assert not canvas.any() and np.any(visible == 0) and np.any(visible == 255)
        assert np.all(extent == 255)
        assert tile.any()


@pytest.mark.parametrize("gap", [0, 1, 31])
def test_flat_png_uses_coverage_and_keeps_the_visible_south_shore(tmp_path, camera, monkeypatch, gap):
    from maapetit.agent.action import _island_stitch as export

    # The corner and the visible pier are both black. Only the coverage mask
    # distinguishes absent observations from legitimately dark map pixels.
    color = np.zeros((16, 48, 3), np.uint8)
    color[-1, -1] = (90, 110, 150)
    mask = np.full(color.shape[:2], 255, np.uint8)
    mask[-4:, :gap] = 0
    monkeypatch.setattr(export, "capture_wasd", lambda *a, **kw: [[color]])
    def render(rows, scale, *, protect_uid):
        assert protect_uid
        return color, mask, {}

    monkeypatch.setattr(export, "stitch_frames", render)

    output = Path(scan(camera, tmp_path, "stitch_flat").diagnostic_path)
    png = cv2.imdecode(np.frombuffer(output.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    assert np.array_equal(png[:, :, :3], color)
    if gap:
        assert png.shape[2] == 4 and np.array_equal(png[:, :, 3], mask)
    else:
        assert png.shape[2] == 3
    info = json.loads(output.with_name("manifest.json").read_text("utf-8"))
    assert info["quality"]["transparent_pixels"] == gap * 4


def test_write_failure_cannot_publish_half_an_export(tmp_path, monkeypatch):
    from maapetit.agent.action._island_stitch import _publish

    def fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", fail_write)
    with pytest.raises(OSError, match="disk full"):
        _publish(tmp_path, np.zeros((32, 32, 3), np.uint8), {})
    assert not list(tmp_path.iterdir())


def test_export_modes_are_explicit_and_never_become_the_default():
    root = Path(__file__).resolve().parents[1]
    source = json.loads((root/"options/Gathering.json").read_text("utf-8"))["option"]["MapSource"]
    assert source["default_case"] == "pano"
    choices = {entry["name"]: entry for entry in source["cases"]}
    for key in ("stitch_hd", "stitch_flat"):
        entry = choices[key]
        params = entry["pipeline_override"]["MaaPetit_IslandMapInit"]["custom_action_param"]
        assert params == {"map_source": key}
        for locale in ("zh_cn", "zh_tw", "en_us", "ja_jp", "ko_kr"):
            labels = json.loads((root / "resource" / "i18n" / f"{locale}.json").read_text("utf-8"))
            assert labels[entry["label"][1:]]


def test_task_help_identifies_the_export_directory_before_opening_the_source_picker():
    root = Path(__file__).resolve().parents[1]
    tasks = json.loads((root / "tasks/Gathering.json").read_text("utf-8"))["task"]
    init = next(t for t in tasks if t["entry"] == "MaaPetit_IslandMapInit")
    for locale in ("zh_cn", "zh_tw", "en_us", "ja_jp", "ko_kr"):
        labels = json.loads((root / "resource" / "i18n" / f"{locale}.json").read_text("utf-8"))
        assert "cache/islands/_stitches" in labels[init["description"][1:]], locale
