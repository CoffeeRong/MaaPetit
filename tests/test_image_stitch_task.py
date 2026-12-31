"""The two image export modes must finish before any island or player lookup."""
from contextlib import nullcontext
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
