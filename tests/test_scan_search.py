"""One M-map session per registered search, with frame-driven input only."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from maapetit.agent.navigation import pose_fusion
from maapetit.agent.navigation._scan_search import MAX_PANS, SEARCH_SECONDS, search_scan
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache, MAP_ZOOM_OUT_PT
from maapetit.agent.navigation.map_session import MapViewSession
from maapetit.agent.navigation.pose_fusion import DetailedPanoLocate, reprobe_player_on_map
from maapetit.agent.task_control import TaskStopped


class View(MapViewSession):
    def __init__(self):
        super().__init__()
        self.opened = self.closed = 0
        self.visible = True

    @contextmanager
    def open(self, runtime):
        self.opened += 1
        try:
            yield runtime.capture()
        finally:
            self.closed += 1

    def is_visible(self, frame, **kwargs):
        return self.visible


class MapRuntime:
    stopped = False

    def __init__(self, *, frozen=False):
        self.frozen = frozen
        self.pans = []
        self.clicks = []
        self.messages = []

    def hold_key(self, *args, **kwargs):
        pytest.fail("must inspect each registered view without a WASD centering pass")

    def swipe(self, *coords, **kwargs):
        self.pans.append(coords)

    def click(self, x, y, **kwargs):
        self.clicks.append((x, y))
        return True

    def capture(self):
        level = 0 if self.frozen else len(self.pans) * 12
        return np.full((720, 1280, 3), level, dtype=np.uint8)

    def log(self, msg, **kwargs):
        self.messages.append(msg)


@pytest.fixture
def scan(tmp_path: Path):
    # Older aligned scans recorded the scale as "default".
    meta = {
        "zoom": "default", "grid_rows": 9, "grid_cols": 4,
        "scan_alignment": {
            "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
            "size": [480, 320], "source": [480, 320], "cell_px": 16, "beach_iou": 0.9,
        },
    }
    # A dark margin is outside the registered map and cannot support a fix.
    covered = np.full((320, 480, 3), 128, dtype=np.uint8)
    return IslandPanoramaCache.from_memory(covered, meta, cache_dir=tmp_path)


def _arrow(direction=(0., 1.)):
    return DetailedPanoLocate(None, 0., False, 0., None, "offscreen", offscreen=True, offscreen_dir_xy=direction)


@pytest.mark.parametrize("after", [0, 1, 3])
def test_accept_first_projected_frame_even_far_from_center(scan, monkeypatch, after):
    cache, rect = scan
    assert cache.reprobe_profile()[2] == ("min",)
    runtime, session = MapRuntime(), View()
    candidate = DetailedPanoLocate((145., 112.), 15., True, 0.83, (254., 428.), "arrow", is_blurred=True)

    def locate(cache, frame, h_rect, **kwargs):
        assert kwargs["min_conf"] >= 0.50
        if len(runtime.pans) == after:
            return candidate
        return _arrow()

    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", locate)
    anchor = reprobe_player_on_map(runtime, cache, rect, map_session=session)
    assert anchor is not None and (anchor.x, anchor.y, anchor.yaw_deg) == (145., 112., 15.)
    assert len(runtime.pans) == anchor.swipes_used == after
    assert all(y2 < y1 for _, y1, _, y2 in runtime.pans)
    assert runtime.clicks == ([MAP_ZOOM_OUT_PT] * 2 if after else [])
    assert session.opened == session.closed == 1


@pytest.mark.parametrize(("scenario", "count"), [
    ("repeated_view", 2), ("arrow_reversal", 1), ("no_marker", 2),
    ("pan_limit", MAX_PANS), ("map_closed", 1),
])
def test_limit_is_shared_across_search_and_arrow_tracking(scan, monkeypatch, scenario, count):
    runtime, session = MapRuntime(frozen=scenario == "repeated_view"), View()

    def locate(*args, **kwargs):
        if scenario == "no_marker":
            return None
        if scenario == "map_closed" and runtime.clicks:
            session.visible = False
        if scenario == "arrow_reversal" and runtime.pans:
            return _arrow((0., -1.))
        if scenario == "pan_limit" and len(runtime.pans) < 2:
            return None
        return _arrow()

    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", locate)
    assert reprobe_player_on_map(runtime, *scan, map_session=session) is None
    assert session.opened == session.closed == 1
    assert len(runtime.pans) == count and scenario in runtime.messages[-1]


def test_recheck_heading_requires_a_single_clear_arrow_at_the_same_location(scan, monkeypatch):
    from types import SimpleNamespace

    from maapetit.agent.navigation import _pose_reprobe as probe
    from maapetit.agent.navigation._player_adaptive import AdaptivePlayerResult
    from maapetit.agent.navigation.map_player_locator import MapPlayerLocateState

    cache, rect = scan
    detection = AdaptivePlayerResult(
        found=True, source="arrow", foot_xy=(206., 178.), arrow_xy=(211., 171.),
        yaw_deg=175., discovered_name="reader",
    )
    arrow = SimpleNamespace(compass_heading_deg=30., is_blurred=False, confidence=0.88, centroid=(211., 172.))
    plate = SimpleNamespace(
        state=MapPlayerLocateState.IN_VIEW, nameplate_bbox=(188, 138, 28, 16), orange_arrow=arrow,
    )
    plates = SimpleNamespace(all_detections=(plate,))
    monkeypatch.setattr(probe, "_locate_player_adaptive", lambda *args, **kwargs: detection)
    monkeypatch.setattr(probe, "locate_map_player", lambda *args, **kwargs: plates)
    monkeypatch.setattr(cache, "match_frame_transform", lambda *args, **kwargs: (True, np.eye(2, 3), 0.85))

    def heading():
        found = probe.locate_player_on_pano_detailed(cache, MapRuntime().capture(), rect)
        assert found and found.frame_xy == detection.foot_xy
        return found.yaw_deg

    assert heading() == pytest.approx(30.)
    plates.all_detections = (plate, plate)
    assert heading() == pytest.approx(175.)
    plates.all_detections = (plate,)
    arrow.is_blurred = True
    assert heading() == pytest.approx(175.)
    arrow.is_blurred = False
    arrow.centroid = (252., 166.)
    assert heading() == pytest.approx(175.)


def test_stop_propagates_and_closes_map(scan, monkeypatch):
    runtime, session = MapRuntime(), View()

    def stopped(*args, **kwargs):
        raise TaskStopped("cancelled")

    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", stopped)
    with pytest.raises(TaskStopped):
        reprobe_player_on_map(runtime, *scan, map_session=session)
    assert session.opened == session.closed == 1 and not runtime.clicks and not runtime.pans


def test_slow_vision_exhausts_budget_before_input(scan):
    runtime, session = MapRuntime(), View()
    cache, rect = scan
    now = 0.

    def slow(frame):
        nonlocal now
        now += SEARCH_SECONDS
        return None, (0., 1.)

    result, count, _ = search_scan(
        runtime, session, cache, runtime.capture(), rect, slow, predicted_xy=None,
        horizontal_scale=1., h_swipe_px=340, v_swipe_px=160,
        max_directed_swipes=3, max_arrow_swipes=16, clock=lambda: now,
    )
    assert result is None and count == 0 and not runtime.pans and not runtime.clicks
