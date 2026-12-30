"""Zoom is measured from the game HUD. Screen observations never substitute for map fixes."""
from __future__ import annotations

from contextlib import contextmanager

import numpy as np
import pytest

from maapetit.agent.navigation import _scan_search as search, map_zoom, pose_fusion
from maapetit.agent.navigation._player_adaptive import AdaptivePlayerResult
from maapetit.agent.navigation.map_panorama import IslandPanoramaCache
from maapetit.agent.navigation.map_session import MapViewSession
from maapetit.agent.navigation.map_zoom import MAP_ZOOM_IN_PT, MAP_ZOOM_OUT_PT, seek_zoom, zoom_fraction
from maapetit.agent.navigation.pose_fusion import DetailedPanoLocate, reprobe_player_on_map

from tests._map_hud import draw_zoom


def view(level, scale=1.0, background=80):
    image = np.full((720, 1280, 3), background, np.uint8)
    if level is not None:
        draw_zoom(image, level, scale)
    return image


class Session(MapViewSession):
    opened = closed = 0
    visible = True

    @contextmanager
    def open(self, runtime):
        self.opened += 1
        try:
            yield runtime.capture()
        finally:
            self.closed += 1

    def is_visible(self, frame, **kwargs):
        return self.visible


class Map:
    stopped = False
    responsive = True

    def __init__(self, level=3):
        self.level = level
        self.events = []
        self.messages = []

    def click(self, x, y, **kwargs):
        assert (x, y) in (MAP_ZOOM_IN_PT, MAP_ZOOM_OUT_PT)
        self.events.append((x, y))
        if self.responsive:
            delta = 1 if (x, y) == MAP_ZOOM_IN_PT else -1
            self.level = min(7, max(0, self.level + delta))
        return True

    def capture(self):
        return view(self.level, background=80 + self.level * 6)

    def swipe(self, *coords, **kwargs):
        self.events.append(coords)
        return True

    def log(self, message, **kwargs):
        self.messages.append(message)


@pytest.mark.parametrize("scale", [0.5, 0.75, 1.0])
def test_read_left_hud_slider_instead_of_yellow_scenery(scale):
    for level in range(8):
        assert zoom_fraction(view(level, scale), scale) == pytest.approx(level / 7, abs=0.01)
    noise = view(None)
    noise[240:390, :90] = (10, 190, 220)
    assert zoom_fraction(noise, scale) is None
    sand = view(7, scale, background=(42, 211, 236))
    assert zoom_fraction(sand, scale) == pytest.approx(1, abs=.01)
    noise[:] = 50
    noise[255:256, 32:58] = (0, 210, 255)
    assert zoom_fraction(noise) is None


@pytest.mark.parametrize("level", [0, 2, 7])
@pytest.mark.parametrize("shift", [-8, 7])
def test_zoom_axis_tracks_both_button_glyphs_when_side_margins_change(level, shift):
    frame = np.roll(view(level), shift, axis=1)
    x = 46 + shift
    frame[222:228, x-10:x+11] = 245
    frame[215:236, x-3:x+4] = 245
    assert zoom_fraction(frame) is None  # One glyph alone must not move the reader.
    frame[434:440, x-8:x+9] = 245
    frame[448:451, 36:38] = 245  # Bright flecks beside the minus sign.
    assert zoom_fraction(frame) == pytest.approx(level / 7, abs=.01)
    frame[245:405, x-25:x+25] = 80
    frame[253:403, x-11:x+12] = (93, 199, 244)
    assert zoom_fraction(frame) is None  # A bare track still lacks the knob shoulders.


@pytest.mark.parametrize("color", [(17, 83, 76), (93, 199, 244)])
def test_isolated_patch_above_the_track_cannot_turn_step_three_into_maximum(color):
    # A dim strip above the dark track appeared in both failed three-click captures.
    frame = view(3)
    frame[247:257, 32:61] = color
    assert zoom_fraction(frame) == pytest.approx(3 / 7, abs=.01)
    frame[350:395, 35:58] = (40, 37, 46)
    assert zoom_fraction(frame) is None


@pytest.mark.parametrize("target,button,end", [("max", MAP_ZOOM_IN_PT, 7), ("min", MAP_ZOOM_OUT_PT, 0)])
@pytest.mark.parametrize("initial", [0, 3, 7])
def test_measure_before_input_and_skip_verified_endpoints(monkeypatch, target, button, end, initial):
    runtime = Map(initial)
    reads = []

    def measure(frame, hs):
        reads.append(len(runtime.events))
        return zoom_fraction(frame, hs)

    monkeypatch.setattr(map_zoom, "zoom_fraction", measure)
    frame = seek_zoom(runtime, runtime.capture(), target, lambda _: True)
    if initial == end:
        assert not runtime.events and reads == [0, 0]
    else:
        count = abs(end-initial)
        assert runtime.events == [button] * count and reads == [*range(count+1), count]
    assert frame is not None and zoom_fraction(frame) == pytest.approx(end / 7, abs=.01)


class WheelMap(Map):
    def scroll(self, x, y, *, dy, steps, **kwargs):
        assert (x, y) == (640, 324)
        self.events.append(("scroll", dy, steps))
        if self.responsive:
            self.level = min(7, max(0, self.level + steps * (1 if dy > 0 else -1)))
        return self.responsive


@pytest.mark.parametrize("target,initial,dy,steps", [
    ("max", 0, 120, [4, 3]), ("min", 7, -120, [4, 3]),
    ("max", 5, 120, [2]), ("min", 1, -120, [1]), ("max", 7, 120, []), ("min", 0, -120, []),
])
def test_wheel_measures_before_each_burst_and_stops_at_target(target, initial, dy, steps):
    runtime = WheelMap(initial)
    frame = seek_zoom(runtime, runtime.capture(), target, lambda _: True)
    assert frame is not None and map_zoom.at_zoom(zoom_fraction(frame), target)
    assert runtime.events == [("scroll", dy, n) for n in steps]


@pytest.mark.parametrize("case", ["ignored", "rejected", "reversed", "unreadable", "partial"])
def test_failed_wheel_measures_remaining_taps(case):
    runtime = WheelMap(3)
    calls = []

    def scroll(x, y, *, dy, steps, **kwargs):
        calls.append(steps)
        runtime.level = {"partial": 4, "reversed": 2}.get(case, 3)
        return case != "rejected"

    def capture():
        return view(None) if case == "unreadable" and not runtime.events else view(runtime.level)

    runtime.scroll = scroll
    runtime.capture = capture
    frame = seek_zoom(runtime, view(3), "max", lambda _: True)
    assert frame is not None and map_zoom.at_zoom(zoom_fraction(frame), "max")
    assert calls == ([4, 3] if case == "partial" else [4])
    assert runtime.events == [MAP_ZOOM_IN_PT] * {"partial": 3, "reversed": 5}.get(case, 4)


@pytest.mark.parametrize("cause", ["focus", "stop", "deadline", "closed"])
def test_no_more_input_when_wheel_loses_map_or_budget(cause):
    runtime = WheelMap(0)
    runtime.focus_lost = False
    now = [0.]

    def scroll(x, y, **kwargs):
        runtime.events.append("scroll")
        runtime.focus_lost = cause == "focus"
        runtime.stopped = cause == "stop"
        now[0] = 1. if cause == "deadline" else 0.
        return False

    runtime.scroll = scroll
    frame = seek_zoom(runtime, view(0), "max", lambda _: not runtime.events or cause != "closed",
                      deadline=1., clock=lambda: now[0])
    assert frame is None and runtime.events == ["scroll"]


def test_unreadable_middle_and_transient_final_frames_do_not_break_burst():
    runtime = Map(0)
    frames = iter([view(0), view(1), *[view(None)] * 5,
                   view(None), view(7), view(None), view(6), view(7), view(7)])
    runtime.capture = lambda: next(frames)
    confirmed = seek_zoom(runtime, view(0), "max", lambda _: True)
    assert confirmed is not None and next(frames, None) is None
    assert runtime.events == [MAP_ZOOM_IN_PT] * 8


@pytest.mark.parametrize("target,button,initial", [("max", MAP_ZOOM_IN_PT, 0), ("min", MAP_ZOOM_OUT_PT, 7)])
@pytest.mark.parametrize("missed,rounds", [(1, 1), (3, 2), (12, 3)])
def test_missed_inputs_retry_within_budget_and_stop_on_success(target, button, initial, missed, rounds):
    runtime = Map(initial)
    click = runtime.click

    def drop_first_taps(*args, **kwargs):
        runtime.responsive = len(runtime.events) >= missed
        return click(*args, **kwargs)

    runtime.click = drop_first_taps
    confirmed = seek_zoom(runtime, view(initial), target, lambda _: True)
    assert confirmed is not None and runtime.events == [button] * (missed + 7)
    assert len(runtime.messages) == rounds


@pytest.mark.parametrize("cause", ["stopped", "closed", "rejected", "deadline"])
def test_safety_checks_interrupt_fixed_taps_without_retry(cause):
    runtime = Map(0)
    click = runtime.click
    now = [0.]

    def input_click(*args, **kwargs):
        click(*args, **kwargs)
        if len(runtime.events) == 3:
            runtime.stopped = cause == "stopped"
            return cause != "rejected"
        return True

    def visible(_):
        if len(runtime.events) == 3:
            now[0] = 1. if cause == "deadline" else 0.
            return cause != "closed"
        return True

    runtime.click = input_click
    assert seek_zoom(runtime, view(0), "max", visible, deadline=1., clock=lambda: now[0]) is None
    assert runtime.events == [MAP_ZOOM_IN_PT] * 3


def test_scan_beach_above_track_cannot_hide_a_valid_thumb():
    # A dark sand strip at y=244 precedes the actual maximum at y=253.
    image = view(7, background=(95, 56, 12))
    image[244:251, 33:60] = (43, 74, 90)
    assert zoom_fraction(image) == pytest.approx(1, abs=.01)
    image[253:277] = (95, 56, 12)
    assert zoom_fraction(image) is None


@pytest.mark.parametrize("level", [0, 7])
def test_antialiased_thumb_edges_and_short_glints(level):
    frame = view(level)
    top = 375 if level == 0 else 253
    frame[top:top + 24, 39] = (36, 158, 223)
    frame[315:317, 33:60] = (9, 181, 224)
    assert zoom_fraction(frame) == pytest.approx(level / 7, abs=.01)


@pytest.mark.parametrize("glitches", [0, 1, 2, 3])
def test_row_change_rechecks_at_rest_and_uses_the_confirmed_tile(tmp_path, glitches):
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    runtime = Map(7)
    east = (860, 290, 420, 290)
    south = (640, 397, 640, 183)
    west = (420, 290, 860, 290)
    # Stop input after the first southward pan. A successful read then
    # attempts the first westward pan of row two, without skipping a tile.
    def pan(*coords, **kwargs):
        runtime.events.append(coords)
        return len(runtime.events) <= 6

    def sea(tile):
        return view(7, background=(160, 70 + 12 * tile, 18))

    first_south = sea(6)
    first_south[244:251, 33:60] = (43, 74, 90)
    samples = iter([*(sea(i) for i in range(1, 6)), *([view(None)] * glitches), first_south])
    runtime.swipe = pan
    runtime.capture = lambda: next(samples)
    assert not cache.build_2d_grid_from_open_map(
        runtime, sea(0), rows=2, cols=6, anchor_nw=False, auto_expand=True, max_zoom=True,
        h_swipe_px=440, v_swipe_px=215,
    )
    count, used, reason = cache.stitch_diagnostics()
    assert used == 0 and not cache.ready and not cache.png_path.exists()
    if glitches < 3:
        assert runtime.events == [east] * 5 + [south, west]
        assert count == 7 and np.array_equal(cache.last_raw_tiles[-1], cache.crop_map_strip(first_south))
        assert "拖动" in reason and next(samples, None) is None
    else:
        assert runtime.events == [east] * 5 + [south]
        assert count == 6 and "缩放条" in reason and next(samples) is first_south


def test_stop_during_zoom_recheck_never_captures_or_pans_again(tmp_path):
    runtime = Map(7)
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    samples = iter([view(None)])
    runtime.capture = lambda: next(samples)
    runtime.sleep = lambda _: setattr(runtime, "stopped", True)
    assert not cache.build_2d_grid_from_open_map(
        runtime, view(7), anchor_nw=False, auto_expand=True, max_zoom=True,
    )
    assert len(runtime.events) == 1 and cache.stitch_diagnostics() == (1, 0, "任务已停止")


def test_only_two_stable_frames_confirm_endpoint():
    runtime = Map(6)
    frames = iter([*[view(6)] * 8, view(7), view(7, background=120), view(7, background=120)])
    runtime.capture = lambda: next(frames)
    result = seek_zoom(runtime, view(7), "max", lambda _: True)
    assert result is not None and result[300, 640, 0] == 120 and runtime.events == [MAP_ZOOM_IN_PT] * 8
    assert next(frames, None) is None


def test_unreadable_stalled_closed_and_stopped_views_do_not_advance():
    runtime = Map()
    runtime.responsive = False
    assert seek_zoom(runtime, view(3), "max", lambda _: True) is None
    assert runtime.events == [MAP_ZOOM_IN_PT] * 24
    runtime.events.clear()
    runtime.capture = lambda: view(None)
    assert seek_zoom(runtime, view(None), "min", lambda _: True) is None
    assert runtime.events == [MAP_ZOOM_OUT_PT] * 24
    runtime.events.clear()
    assert seek_zoom(runtime, view(6), "max", lambda _: False) is None
    runtime.stopped = True
    assert seek_zoom(runtime, view(2), "max", lambda _: True) is None
    assert not runtime.events


def test_retries_never_use_frames_from_an_earlier_round():
    runtime = Map(0)

    def moving_scene():
        nonlocal bright
        bright = not bright
        return view(7, background=150 if bright else 80)

    bright = False
    runtime.capture = moving_scene
    assert seek_zoom(runtime, view(0), "max", lambda _: True) is None
    assert runtime.events == [MAP_ZOOM_IN_PT]
    assert len(runtime.messages) == 3 and "未取得连续稳定画面" in runtime.messages[-1]


def reference(tmp_path):
    return IslandPanoramaCache.from_memory(
        np.full((480, 800, 3), 120, np.uint8), {"zoom": "max", "grid_rows": 15, "grid_cols": 9},
        cache_dir=tmp_path,
    )


def test_legacy_registered_zoom_profile_does_not_override_maximum(tmp_path):
    cache, _ = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": 0.95,
    }
    assert cache.scan_alignment and cache.reprobe_profile()[2] == ("max",)


@pytest.mark.parametrize("wrong_name", [False, True])
def test_one_session_wide_center_then_full_zoom_projection_only(tmp_path, monkeypatch, wrong_name):
    cache, rect = reference(tmp_path)
    runtime, session = Map(), Session()
    observed = []

    def marker(frame, **kwargs):
        assert zoom_fraction(frame) == pytest.approx(0, abs=0.01)
        observed.append("wide")
        xy = (904., 215.) if len(observed) == 1 else (644., 325.)
        return AdaptivePlayerResult(found=True, foot_xy=xy, discovered_name="player")

    def projection(cache, frame, h_rect, **kwargs):
        assert zoom_fraction(frame) == pytest.approx(1, abs=0.01)
        observed.append("detail")
        return DetailedPanoLocate((105., 204.), 27., True, 0.86, (630., 322.), "arrow",
                                  discovered_name="another" if wrong_name else "player")

    monkeypatch.setattr(search, "observe_marker", marker)
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", projection)
    anchor = reprobe_player_on_map(runtime, cache, rect, predicted_xy=(0., 0.), map_session=session)
    if wrong_name:
        assert anchor is None and "player_changed" in runtime.messages[-1]
    else:
        assert anchor and (anchor.x, anchor.y, anchor.swipes_used) == (105., 204., 1)
    assert observed == ["wide", "wide", "detail"]
    assert session.opened == session.closed == 1
    assert runtime.events == [MAP_ZOOM_OUT_PT] * 3 + [(772, 236, 508, 345)] + [MAP_ZOOM_IN_PT] * 7


@pytest.mark.parametrize("edge", [False, True])
def test_overview_search_unmasks_toolbar_and_follows_edge_without_reopening(tmp_path, monkeypatch, edge):
    cache, rect = reference(tmp_path)
    runtime, session = Map(0), Session()
    pans = []

    def capture():
        jitter = max(0, len(pans) - int(edge))
        return view(runtime.level, background=45 + 25 * jitter)

    def marker(frame, **kwargs):
        if len(pans) < 3:
            return None
        return AdaptivePlayerResult(found=True, foot_xy=(640., 324.), discovered_name="player")

    def projection(cache, frame, h_rect, **kwargs):
        assert zoom_fraction(frame) == pytest.approx(1, abs=.01)
        return DetailedPanoLocate((105., 204.), 27., True, .86, (630., 322.), "arrow", discovered_name="player")

    monkeypatch.setattr(runtime, "capture", capture)
    monkeypatch.setattr(runtime, "swipe", lambda *args, **kwargs: pans.append(args))
    monkeypatch.setattr(search, "observe_marker", marker)
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", projection)
    hit = reprobe_player_on_map(runtime, cache, rect, predicted_xy=(110., 410.), map_session=session)
    assert hit and hit.swipes_used == 3 and session.opened == session.closed == 1
    assert pans[0][3] < pans[0][1] and pans[1][2] > pans[1][0]
    assert (pans[1][3] == pans[1][1]) == edge
    assert pans[2][3] < pans[2][1]


def test_frozen_overview_stops_after_two_different_pans(tmp_path, monkeypatch):
    cache, rect = reference(tmp_path)
    runtime, session = Map(0), Session()
    monkeypatch.setattr(search, "observe_marker", lambda *args, **kwargs: None)
    assert reprobe_player_on_map(runtime, cache, rect, map_session=session) is None
    assert len(runtime.events) == 2 and runtime.events[0] != runtime.events[1]
    assert all(len(pan) == 4 for pan in runtime.events)
    assert session.opened == session.closed == 1
    assert "repeated_view" in runtime.messages[-1]


@pytest.mark.parametrize("case", ["steady", "conflict", "recentered", "closed_after_pan", "partial", "partial_conflict"])
def test_direction_uses_only_the_settled_pair_from_the_current_view(tmp_path, monkeypatch, case):
    import cv2

    from maapetit.agent.navigation._zoom_marker import read_zoom_marker

    reposition = case in ("recentered", "closed_after_pan")
    plate = (620, 240, 40, 20)

    class Captures(Map):
        details = 0

        def capture(self):
            frame = super().capture()
            if self.level == 7:
                self.details += 1
                if self.details == 4 and case == "closed_after_pan":
                    return view(None)
                if self.details == 1 and case in ("conflict", "partial_conflict"):
                    return frame
                # Before the recentering swipe, the avatar is near the right edge.
                shift = 338 if reposition and self.details <= 2 else 0
                points = np.int32([[675, 282], [660, 268], [660, 296]]) + (shift, 0)
                cv2.fillConvexPoly(frame, points.astype(np.int32), (40, 162, 250))
            return frame

    def project(cache, frame, *args, **kwargs):
        x, y, w, h = plate
        if reposition and runtime.details <= 2:
            x += 338
        pointer = read_zoom_marker(frame, (x, y, w, h), 1.)
        assert pointer is not None
        name = "树" if case.startswith("partial") else "player"
        return DetailedPanoLocate((100., 110.), pointer.heading, True, .93, pointer.feet, "arrow",
                                  discovered_name=name, zoom_marker=pointer, candidates_pano=((name, 100., 110.),))

    runtime, session = Captures(0), Session()
    monkeypatch.setattr(search, "observe_marker", lambda *a, **k: AdaptivePlayerResult(
        found=True, foot_xy=(640., 328.), discovered_name="橡树" if case.startswith("partial") else "player",
    ))
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", project)
    anchor = reprobe_player_on_map(runtime, *reference(tmp_path), map_session=session)
    assert runtime.details == (4 if reposition else 2)
    assert session.opened == session.closed == 1
    if case in ("closed_after_pan", "partial_conflict"):
        assert anchor is None
    else:
        assert anchor and anchor.yaw_known == (case != "conflict")
        assert anchor.swipes_used == int(reposition)


def test_magnification_can_push_marker_to_edge_but_only_one_fine_correction_is_allowed(tmp_path, monkeypatch):
    runtime, session = Map(0), Session()
    points = iter([(980., 390.), (914., 370.)])

    def projection(*args, **kwargs):
        return DetailedPanoLocate((100., 110.), 25., True, .93, next(points), "arrow",
                                  discovered_name="player", is_blurred=True)

    monkeypatch.setattr(search, "observe_marker", lambda *a, **k: AdaptivePlayerResult(
        found=True, foot_xy=(729., 328.), discovered_name="player",
    ))
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", projection)
    anchor = reprobe_player_on_map(runtime, *reference(tmp_path), map_session=session)
    assert anchor and anchor.swipes_used == 1 and next(points, None) is None
    assert session.opened == session.closed == 1
    assert runtime.events[:-1] == [MAP_ZOOM_IN_PT] * 7 and len(runtime.events[-1]) == 4


@pytest.mark.parametrize("x", [440., 840.])
def test_clamped_overview_recovers_on_the_same_side_if_max_zoom_hides_the_player(tmp_path, monkeypatch, x):
    cache, rect = reference(tmp_path)
    runtime, session = Map(0), Session()
    projected = []

    def coarse(*args, **kwargs):
        return AdaptivePlayerResult(found=True, foot_xy=(x, 324.), discovered_name="reader")

    def projection(*args, **kwargs):
        projected.append(runtime.level)
        if len(projected) == 1:
            return None
        return DetailedPanoLocate((105., 204.), 27., True, .86, (630., 322.), "arrow",
                                  discovered_name="reader")

    monkeypatch.setattr(search, "observe_marker", coarse)
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", projection)
    anchor = reprobe_player_on_map(runtime, cache, rect, map_session=session)
    assert anchor and anchor.swipes_used == 3 and projected == [7, 7]
    pans = [e for e in runtime.events if len(e) == 4]
    assert all((left - right) * (x - 640) > 0 and y1 == y2 for left, y1, right, y2 in pans)
    assert len(pans) == 3 and session.opened == session.closed == 1


def test_no_coarse_player_no_zoom_in_or_full_scan(tmp_path, monkeypatch):
    runtime, session = Map(7), Session()
    monkeypatch.setattr(search, "observe_marker", lambda *a, **k: None)
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", lambda *a, **k: pytest.fail("wrong scale"))
    assert reprobe_player_on_map(runtime, *reference(tmp_path), map_session=session) is None
    assert session.closed == session.opened == 1
    assert runtime.events[:7] == [MAP_ZOOM_OUT_PT] * 7
    assert runtime.level == 0 and len(runtime.events) == 9


def test_fine_matching_and_inputs_stop_after_slow_marker_read(tmp_path, monkeypatch):
    runtime, session = Map(0), Session()
    now = [0.]

    def marker(*args, **kwargs):
        now[0] += search.SEARCH_SECONDS
        return AdaptivePlayerResult(found=True, foot_xy=(620., 320.), discovered_name="player")

    monkeypatch.setattr(search, "observe_marker", marker)
    cache, rect = reference(tmp_path)
    hit, count, _ = search.search_scan(
        runtime, session, cache, view(0), rect, lambda _: pytest.fail("over budget"),
        predicted_xy=None, horizontal_scale=1., h_swipe_px=340, v_swipe_px=160,
        max_directed_swipes=3, max_arrow_swipes=16, clock=lambda: now[0],
    )
    assert hit is None and count == 0 and not runtime.events


def test_changed_zoom_during_sweep_cannot_publish_partial_scan(tmp_path):
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    runtime = Map(6)
    assert not cache.build_2d_grid_from_open_map(
        runtime, view(7), rows=4, cols=4, anchor_nw=False, auto_expand=True, max_zoom=True,
    )
    assert len(runtime.events) == 1 and not cache.ready


def test_no_truncated_map_when_pan_is_rejected_or_edge_not_reached(tmp_path):
    runtime = Map(7)
    cache = IslandPanoramaCache(cache_dir=tmp_path)
    runtime.swipe = lambda *args, **kwargs: False
    for anchor in (True, False):
        assert not cache.build_2d_grid_from_open_map(
            runtime, view(7), anchor_nw=anchor, max_zoom=True, auto_expand=True,
        )
    assert not cache.ready and not cache.png_path.exists()
    assert cache.is_collapsed({"zoom": "max", "raw_tile_count": 135, "tile_count": 84})
    assert cache.is_collapsed({"zoom": "max", "raw_tile_count": 135, "tile_count": 131, "incomplete_grid": True})
    assert not cache.is_collapsed({"zoom": "max", "raw_tile_count": 135, "tile_count": 135})


def test_only_centered_name_can_replace_weak_cached_identity(tmp_path, monkeypatch):
    cache, rect = reference(tmp_path)
    runtime, session = Map(), Session()
    received = []

    def marker(frame, **kwargs):
        received.append(kwargs["self_name"])
        if len(received) == 1:
            return AdaptivePlayerResult(found=True, foot_xy=(925., 320.), discovered_name="edge-noise")
        return AdaptivePlayerResult(found=True, foot_xy=(642., 320.), discovered_name="correct")

    def projection(*args, **kwargs):
        return DetailedPanoLocate((130., 100.), 30., True, .95, (642., 320.), "arrow", discovered_name="correct")

    monkeypatch.setattr(search, "observe_marker", marker)
    monkeypatch.setattr(pose_fusion, "locate_player_on_pano_detailed", projection)
    anchor = reprobe_player_on_map(runtime, cache, rect, self_name="岛", map_session=session)
    assert anchor and anchor.swipes_used == 1 and received == [None, None]
    assert session.closed == session.opened == 1


def test_extended_border_preserves_valid_pixels_without_adding_observations():
    from maapetit.agent.navigation._panorama_spherical import unwarp_spherical_strip

    raw = np.full((398, 1120, 3), 150, np.uint8)
    black, mask = unwarp_spherical_strip(raw, return_mask=True)
    padded, actual = unwarp_spherical_strip(raw, return_mask=True, extend_border=True)
    assert np.array_equal(actual, mask) and not mask.all()
    assert np.array_equal(black[mask], padded[mask])
    assert np.any(black[~mask] == 0) and padded.min() >= 149


def test_scaled_max_view_keeps_original_viewport_before_projection(tmp_path):
    from maapetit.agent.navigation.map_panorama import ISLAND_2D_CONFIG

    cache, _ = IslandPanoramaCache.from_memory(
        np.full((600, 970, 3), 70, np.uint8),
        {"zoom": "max", "scale": .75, "tile_w": 840, "tile_h": 391,
         "unwarp": {"model": "spherical_pinhole_v2", "y_stretch": 1.31}},
        cache_dir=tmp_path, config=ISLAND_2D_CONFIG, runtime_horizontal_scale=.75,
    )
    strip = cache.crop_map_strip(view(7, scale=.75))
    assert strip.shape[:2] == (398, 1120)
    assert cache._prep_strip_scaled(view(7, scale=.75)).shape[:2] == (391, 840)


@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("row", [-1, 1])
def test_clamp_transfers_only_to_same_identity_and_side(side, row):
    from dataclasses import replace
    from maapetit.agent.navigation._player_adaptive import AdaptivePlayerCandidate
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    coarse = (640. + 300*side, 324. + 120*row)
    arrow = (coarse[0], coarse[1] - 20)
    candidate = AdaptivePlayerCandidate(coarse, arrow, 0., .95, "arrow", "player")
    marker = AdaptivePlayerResult(True, foot_xy=coarse, arrow_xy=arrow, source="arrow", discovered_name="player",
                                  candidates=(candidate,), selected_plate=(int(coarse[0])-20, int(coarse[1])-48, 40, 20))
    center = search._OverviewCenter(1.)
    assert center.drag(coarse, marker)
    assert center.drag(coarse, marker)
    assert center.drag(coarse, marker) is None
    plate = (620 + side*470, 266 + row*130, 40, 20)
    pointer = ZoomMarker(plate, arrow, 0.)
    hit = DetailedPanoLocate((92., 180.), 0., True, .94, pointer.feet, "arrow", "player",
                             candidates_pano=(("player", 92., 180.),), zoom_marker=pointer)
    assert center.detail_drag(hit, "player") is None
    assert center.detail_drag(replace(hit, ambiguous=True), "player")
    assert center.detail_drag(replace(hit, confidence=.52), "player")
    assert center.detail_drag(replace(hit, frame_xy=(640. - side*470, 324.)), "player")
    assert center.detail_drag(replace(hit, discovered_name="other"), "player")


@pytest.mark.parametrize("x,original,predicted,accepted", [
    (300., True, True, True), (600., True, True, False), (300., False, True, False),
    (300., True, False, True), (300., False, False, False),
])
def test_two_matching_overview_labels_only_guide_verified_detail(tmp_path, monkeypatch, x, original, predicted, accepted):
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    cache, rect = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": .95,
    }
    runtime = Map(0)
    player = search.ScanPlayer("Maple", "Forest", 1.)
    player.unverified_plate = ("Maple", (620, 282, 40, 20))
    centers = iter((None, (640., 324.)))
    monkeypatch.setattr(player, "paired_hint", lambda: next(centers))
    monkeypatch.setattr(search, "observe_marker", lambda *a, **kw: None)
    monkeypatch.setattr(ZoomMarker, "confirmed_by", lambda *a: True)
    pointer = ZoomMarker((620, 282, 40, 20), (650., 324.), 0.)
    name = "Maple" if original else "Other"
    hit = DetailedPanoLocate((x, 240.), 0., True, .95, pointer.feet, "arrow", name,
                             zoom_marker=pointer, candidates_pano=((name, x, 240.),))
    fix, pans, state = search.search_scan(
        runtime, Session(), cache, view(0), rect, lambda f: (hit, None), predicted_xy=(300., 240.) if predicted else None,
        horizontal_scale=1., h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3, max_arrow_swipes=16,
        player=player, clock=lambda: 0.,
    )
    assert not pans and bool(fix) == accepted
    assert state == ("min_to_max" if accepted else "pointer_unconfirmed")


def _verified_map(tmp_path, kind):
    if kind == "flat":
        from maapetit.agent.navigation.flat_map import ChunkGrid

        grid = ChunkGrid((0., 192., 384., 576., 768.), (0., 162., 324.), 192., 162.)
        meta = dict(stitch_mode="flat_wasd_rows", flat_rectified=True, tile_px=16,
                    stitch=dict(projection_slope=.00018), world_grid=dict(width=64, height=32),
                    chunk_grid={**grid.to_dict(), "world_score": .86},
                    game_cache=dict(uid="test", scene=2, map_id=1, snapshot="d" * 24, snapshot_version=2))
        return IslandPanoramaCache.from_memory(np.full((512, 1024, 3), 120, np.uint8), meta, cache_dir=tmp_path)
    cache, rect = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": .95,
    }
    return cache, rect


@pytest.mark.parametrize("key,value", [
    ("snapshot", "x"*24), ("snapshot", "bad"), ("uid", ""), ("scene", None),
    ("map_id", None), ("world_score", True), ("world_score", 1.7), ("world_score", .25),
])
def test_damaged_grid_cannot_authorize_skipping_identity_search(tmp_path, key, value):
    cache, _ = _verified_map(tmp_path, "flat")
    assert cache.localization_bounds is not None
    cache.meta["chunk_grid" if key == "world_score" else "game_cache"][key] = value
    assert cache.localization_bounds is None


@pytest.mark.parametrize("kind", ["flat", "hd"])
def test_covered_projection_needs_a_real_prior_and_two_independent_positions(tmp_path, kind):
    from dataclasses import replace

    cache, _ = _verified_map(tmp_path, kind)
    hit = DetailedPanoLocate((300., 240.), 180., False, .85, (640., 300.), "covered", "Maple",
                             candidates_pano=(("Maple", 300., 240.),))
    earlier = replace(hit, pano_xy=(301., 237.), confidence=.72)
    check = search._covered_position
    pos = check(hit, earlier, "maple", (290., 245.), cache, 1.)
    assert pos and pos.confidence == .72 and pos.source == "name_only" and not pos.yaw_known
    for sample in (None, replace(earlier, confidence=.69), replace(earlier, pano_xy=(306., 240.)),
                   replace(earlier, frame_xy=(645., 300.)), replace(earlier, discovered_name="Other"),
                   replace(earlier, ambiguous=True), replace(earlier, offscreen=True),
                   replace(earlier, is_blurred=True), replace(earlier, candidates_pano=())):
        assert not check(hit, sample, "maple", (290., 245.), cache, 1.)
    assert not check(hit, earlier, "maple", None, cache, 1.)
    assert not check(hit, earlier, "maple", (500., 245.), cache, 1.)
    if kind == "flat":
        cache.meta["chunk_grid"].pop("world_score")
        assert not check(hit, earlier, "maple", (290., 245.), cache, 1.)


@pytest.mark.parametrize("hs", [1., 16/21, .5])
@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("row", [-1, 1])
def test_registered_corner_search_brings_the_nearer_drag_forward_without_losing_coverage(tmp_path, hs, side, row):
    cache, _ = IslandPanoramaCache.from_memory(
        np.full((1280, 1920, 3), 120, np.uint8), {"zoom": "max"}, cache_dir=tmp_path,
    )

    def drags(target):
        sweep = search._OverviewSweep(cache, target, hs, 340, 160)
        result = []
        for _ in range(search.MAX_PANS):
            x, y, u, v = sweep.next_swipe(False)
            assert 140 <= min(x, u) and max(x, u) <= 1140 and 100 <= min(y, v) and max(y, v) <= 480
            result.append((u-x, v-y))
        assert sweep.next_swipe(False) is None
        return result

    corner = (960+side*640, 640+row*560)
    normal = drags(corner)
    assert normal[0] == (0, -row*160)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [1920, 1280], "source": [1920, 1280], "cell_px": 16, "beach_iou": .92,
    }
    assert drags((960+side*60, 640+row*560)) == normal
    assert drags((960+side*640, 640+row*60)) == normal
    assert drags((960+side*1024, 640+row*730)) == normal
    assert drags(corner) == [normal[1], normal[0], *normal[2:]]


def test_hint_directs_first_pan_then_keeps_bounded_fallback(tmp_path):
    cache, _ = reference(tmp_path)
    swipes = []
    for offset in ((220., 160.), (-220., -160.), (12., 5.)):
        y, x = cache.pano_gray.shape
        hint = (x / 2 + offset[0], y / 2 + offset[1])
        sweep = search._OverviewSweep(cache, None, 1., 340, 160, search_hint=hint)
        swipes.append(sweep.next_swipe(False))
        assert sweep.next_swipe(False)
    east, west, local = swipes
    assert east[0] > east[2] and east[1] > east[3]
    assert west[0] < west[2] and west[1] < west[3]
    assert local == search._OverviewSweep(cache, None, 1., 340, 160).next_swipe(False)


def test_pointer_recheck_cannot_follow_a_different_name(tmp_path, monkeypatch):
    runtime = Map(0)
    cache, rect = reference(tmp_path)
    player = search.ScanPlayer(None, "Forest", 1.)
    observations = iter((None, AdaptivePlayerResult(True, foot_xy=(640., 324.), discovered_name="Other")))

    def marker(*args, **kwargs):
        result = next(observations)
        player.unverified_plate = None if result else ("Maple", (620, 240, 40, 20))
        return result

    monkeypatch.setattr(search, "observe_marker", marker)
    fix, pans, state = search.search_scan(
        runtime, Session(), cache, view(0), rect, lambda f: (None, None), predicted_xy=None, horizontal_scale=1.,
        h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3, max_arrow_swipes=16, player=player, clock=lambda: 0.,
    )
    assert fix is None and not pans and state == "player_changed"
    assert not runtime.events


@pytest.mark.parametrize("elapsed,expected", [(0., "min_to_max"), (4., "timeout_verify")])
def test_late_projection_has_bounded_final_verification(tmp_path, monkeypatch, elapsed, expected):
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    now = [0.]
    runtime = Map(0)
    cache, rect = reference(tmp_path)
    def marker(*a, **kw):
        now[0] = 7.
        return AdaptivePlayerResult(True, foot_xy=(640., 324.), discovered_name="player")
    def project(frame):
        now[0] = 12.484
        pointer = ZoomMarker((620, 240, 40, 20), (650., 275.), 0.)
        return DetailedPanoLocate((300., 240.), 0., True, .95, pointer.feet, "arrow",
                                  "player", zoom_marker=pointer), None
    def verify(*a):
        now[0] += elapsed
        return True
    monkeypatch.setattr(search, "observe_marker", marker)
    monkeypatch.setattr(ZoomMarker, "confirmed_by", verify)
    fix, pans, state = search.search_scan(
        runtime, Session(), cache, view(0), rect, project, predicted_xy=None, horizontal_scale=1.,
        h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3, max_arrow_swipes=16, clock=lambda: now[0],
    )
    assert state == expected and not pans
    assert bool(fix) == (elapsed == 0.)
    assert runtime.events == [MAP_ZOOM_IN_PT] * 7


@pytest.mark.parametrize("other,delta,ok", [("Maple", 4., True), ("Other", 1., False), ("Maple", 18., False)])
def test_occluded_pointer_needs_a_repeatable_named_location(tmp_path, monkeypatch, other, delta, ok):
    runtime = Map(0)
    cache, rect = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": .95,
    }
    marker = AdaptivePlayerResult(True, foot_xy=(640., 324.), discovered_name="Maple")
    monkeypatch.setattr(search, "observe_marker", lambda *a, **kw: marker)
    hits = iter([("Maple", 0.), (other, delta)])
    def project(frame):
        name, shift = next(hits)
        return DetailedPanoLocate((300.+shift, 240.), 45., True, .9, (640., 324.), "name_only", name), None
    fix, pans, state = search.search_scan(
        runtime, Session(), cache, view(0), rect, project, predicted_xy=None, horizontal_scale=1.,
        h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3, max_arrow_swipes=16,
        player=search.ScanPlayer("Maple", "Forest", 1.), clock=lambda: 0.,
    )
    assert state == ("min_to_max" if ok else "player_changed")
    assert bool(fix) == ok and not pans
    assert not fix or not fix.yaw_known
    assert next(hits, None) is None


def test_edge_hint_has_one_use_and_requires_nearby_prediction(tmp_path):
    cache, _ = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": .95,
    }
    for name, scale, dx in [("Maple", 1., 5.), ("Other", 1., 5.), ("Maple", .8, 5.), ("Maple", 1., 70.)]:
        cache.remember_overview("Maple", 1., (100., 140.), (-240., 0.), None)
        edge, _ = cache.take_overview(name, scale, (100. + dx, 140.))
        assert bool(edge[0]) == (name == "Maple" and scale == 1. and dx == 5.)
        assert cache.take_overview("Maple", 1., (100., 140.)) == ((0., 0.), None)


@pytest.mark.parametrize("case", [
    "fresh", "different", "revised", "far", "no_prediction", "no_pointer", "stale", "lost",
    "covered", "blurred", "weak", "other", "wrong_location", "duplicate", "conflicting_yaw",
    "other_candidate", "shifted_candidate", "nonfinite_candidate",
])
def test_previous_overview_can_only_direct_a_new_independent_detail_check(tmp_path, monkeypatch, case):
    from dataclasses import replace
    from maapetit.agent.navigation._zoom_marker import ZoomMarker
    from tests._map_hud import badge

    class Lens(Map):
        def __init__(self, first):
            super().__init__(0)
            self.first = first

        def capture(self):
            frame = super().capture()
            self.label = badge(frame, 640, y=282, pointer=self.first or case != "no_pointer")
            if not self.first and case == "duplicate":
                badge(frame, 420, y=282)
            return frame

        def ocr(self, **kwargs):
            return [self.label] if self.first else []

    cache, rect = _verified_map(tmp_path, "camera")
    cache.meta["map_revision"] = "initial"
    marker = ZoomMarker((620, 282, 40, 20), (665., 324.), 90.)
    valid = DetailedPanoLocate((300., 240.), 90., True, .88, marker.feet, "arrow", "Maple",
                               zoom_marker=marker, candidates_pano=(("Maple", 300., 240.),))
    checks = []

    def locate(first, result, prediction=(300., 240.), name="Maple"):
        runtime = Lens(first)

        def probe(image):
            assert runtime.level == 7
            checks.append(first)
            return result, None

        fix, pans, _ = search.search_scan(
            runtime, Session(), cache, runtime.capture(), rect, probe, predicted_xy=prediction,
            horizontal_scale=1., h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3,
            max_arrow_swipes=16, player=search.ScanPlayer(name, None, 1.), clock=lambda: 0.,
        )
        assert pans <= search.MAX_PANS
        return fix

    assert locate(True, valid, None)
    if case == "revised":
        cache.meta["map_revision"] = "new"
    if case == "conflicting_yaw":
        monkeypatch.setattr(ZoomMarker, "confirmed_by", lambda *args: False)
    if case == "stale":
        assert not locate(False, None, None)
    prediction = {"far": (600., 240.), "no_prediction": None}.get(case, (300., 240.))
    observed = {
        "lost": None, "covered": replace(valid, source="name_only", yaw_known=False, zoom_marker=None),
        "weak": replace(valid, confidence=.59), "blurred": replace(valid, is_blurred=True),
        "other": replace(valid, discovered_name="Birch"), "wrong_location": replace(valid, pano_xy=(666., 240.)),
        "other_candidate": replace(valid, candidates_pano=(("Oak", 300., 240.),)),
        "shifted_candidate": replace(valid, candidates_pano=(("Maple", 302., 240.),)),
        "nonfinite_candidate": replace(valid, candidates_pano=(("Maple", float("nan"), 240.),)),
    }.get(case, valid)
    fix = locate(False, observed, prediction, "Oak" if case == "different" else "Maple")
    assert bool(fix) == (case == "fresh")
    if case in ("different", "revised", "far", "no_prediction", "no_pointer", "stale", "duplicate"):
        assert checks == [True]
    else:
        assert False in checks
    # A recovered or failed view cannot perpetuate a previous visual match.
    assert not locate(False, valid)


def test_full_zoom_compensates_one_lost_tick_only_after_measured_progress():
    runtime = WheelMap(0)
    send = runtime.scroll
    calls = []

    def lose_tick(x, y, *, dy, steps, **kwargs):
        calls.append(steps)
        return send(x, y, dy=dy, steps=steps - 1, **kwargs)

    runtime.scroll = lose_tick
    assert seek_zoom(runtime, runtime.capture(), "max", lambda _: True) is not None
    assert calls == [4, 5]
    assert len(runtime.events) == 2 and runtime.level == 7


@pytest.mark.parametrize("shape", [(360, 640), (720, 1280, 3), (200, 320, 4)])
def test_settling_compares_the_center_only_and_never_wraps_uint8(shape):
    from types import SimpleNamespace
    from maapetit.agent.navigation.map_session import _settle_center_roi

    start = np.full(shape, 255, np.uint8)
    falling, rising = np.zeros_like(start), start.copy()
    stable = rising.copy()
    if shape[0] > 360:
        stable[:180] = 0
    frames = iter((falling, rising, stable))
    runtime = SimpleNamespace(stopped=False, sleep=lambda _: None, capture=lambda: next(frames))
    assert _settle_center_roi(runtime, start) is stable

@pytest.mark.parametrize("confirmed", [True, False])
def test_last_frame_occlusion_needs_another_arrow_on_same_plate(tmp_path, monkeypatch, confirmed):
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    cache, rect = reference(tmp_path)
    cache.meta["scan_alignment"] = {
        "method": "beach_affine_v1", "to_map": [[1., 0., 0.], [0., 1., 0.]],
        "size": [800, 480], "source": [800, 480], "cell_px": 16, "beach_iou": .95,
    }
    marker = AdaptivePlayerResult(True, foot_xy=(640., 324.), discovered_name="Maple")
    monkeypatch.setattr(search, "observe_marker", lambda *a, **kw: marker)
    monkeypatch.setattr(ZoomMarker, "confirmed_by", lambda *a: confirmed)
    arrow = ZoomMarker((620, 282, 40, 20), (650., 324.), 19.)
    hits = iter([
        DetailedPanoLocate((300., 240.), 0., False, .8, arrow.feet, "name_only", "Maple"),
        DetailedPanoLocate((301., 240.), 19., True, .81, arrow.feet, "arrow", "Maple", zoom_marker=arrow),
    ])
    fix, pans, state = search.search_scan(
        Map(0), Session(), cache, view(0), rect, lambda f: (next(hits), None), predicted_xy=None,
        horizontal_scale=1., h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3, max_arrow_swipes=16,
        player=search.ScanPlayer("Maple", "Forest", 1.), clock=lambda: 0.,
    )
    assert state == "min_to_max" and not pans and fix
    assert fix.yaw_known == confirmed
    assert fix.source == ("arrow" if confirmed else "name_only")


@pytest.mark.parametrize("detail,known", [(False, True), (True, True), (False, False), (True, False)])
def test_two_plausible_names_cannot_be_disambiguated_by_one_visible_pointer(monkeypatch, detail, known):
    from maapetit.agent.navigation import _scan_player as players
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    a, b = (615, 230, 50, 20), (685, 230, 50, 20)
    names = [("Maple", a, .98), ("Maple" if known else "Cedar", b, .98)]
    monkeypatch.setattr(players, "map_name_boxes", lambda *args: names)
    monkeypatch.setattr(players, "_outlined", lambda *args: True)
    monkeypatch.setattr(players, "measure_pointer",
                        lambda _, box, *args, **kw: ZoomMarker(a, (655., 275.), 0.) if box == a else None)
    target = "Maple" if known else None
    player = players.ScanPlayer(target, "Forest", 1.)
    assert player.observe(view(7), None, detail=detail) is None
    assert not player.unverified_plate and player.name == target


@pytest.mark.parametrize("fault", [
    "ok", "same_stamp", "no_stamp", "other", "one_letter", "weak", "edge", "covered",
    "no_arrow", "far", "unsettled", "template", "stopped", "changed",
])
@pytest.mark.parametrize("kind", ["flat", "hd"])
def test_reuse_maximum_requires_a_fresh_unchanged_named_view(tmp_path, monkeypatch, fault, kind):
    from dataclasses import replace
    from maapetit.agent.frame_clock import capture_window, remember_capture, captured_ms
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    runtime = Map(7)
    cache, rect = _verified_map(tmp_path, kind)
    pointer = ZoomMarker((620, 250, 40, 20), (650., 285.), 0.)
    monkeypatch.setattr(ZoomMarker, "confirmed_by", lambda *a: fault != "no_arrow")
    hit = DetailedPanoLocate((300., 240.), 0., True, .95, pointer.feet, "arrow", "Maple",
                             zoom_marker=pointer, candidates_pano=(("Maple", 300., 240.),))
    events = []

    def projected(frame):
        result = replace(hit, captured_ms=captured_ms(frame))
        if fault == "other":
            result = replace(result, discovered_name="Cedar")
        if fault == "one_letter":
            result = replace(result, discovered_name="M")
        if fault == "weak":
            result = replace(result, confidence=.69)
        if fault == "edge":
            result = replace(result, frame_xy=(65., 201.))
        if fault in ("covered", "template"):
            result = replace(result, source=fault)
        if fault == "far":
            result = replace(result, pano_xy=(730., 380.))
        return result, None

    def capture():
        frame = view(6 if fault == "changed" else 7, background=155 if fault == "unsettled" else 80)
        if fault != "no_stamp":
            remember_capture(frame, 55 if fault == "same_stamp" else 175)
        if fault == "stopped":
            runtime.stopped = True
        return frame

    monkeypatch.setattr(runtime, "capture", capture)
    monkeypatch.setattr(search, "seek_zoom", lambda *a, **kw: events.append("normal"))
    with capture_window():
        frame = view(7)
        remember_capture(frame, 55)
        result, pans, reason = search.search_scan(
            runtime, Session(), cache, frame, rect, projected, predicted_xy=(302., 242.),
            horizontal_scale=1., h_swipe_px=340, v_swipe_px=160, max_directed_swipes=3,
            max_arrow_swipes=16, self_name="Maple", planet_name="Forest", clock=lambda: .2,
        )
    assert not pans and not runtime.events
    assert bool(result) == (fault == "ok")
    if result:
        assert reason == "verified_max" and result.captured_ms == 175
    assert events == ([] if fault in ("stopped", "ok") else ["normal"])


@pytest.mark.parametrize("scale", [.76, 1., 1.2])
@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("other,offset,ok", [("Maple", 260, False), ("Cedar", 260, True), ("Cedar", 70, False)])
def test_name_identity_and_pointer_footprints_are_independent(monkeypatch, scale, known, other, offset, ok):
    from maapetit.agent.navigation import _scan_player as players
    from maapetit.agent.navigation._zoom_marker import ZoomMarker

    a = (400, 230, 50, 20)
    b = (400 + round(offset * scale), 232, 50, 20)
    names = [("Maple", a, .98), (other, b, .98)]
    monkeypatch.setattr(players, "map_name_boxes", lambda *args: names)
    monkeypatch.setattr(players, "_outlined", lambda *args: True)
    monkeypatch.setattr(players, "measure_pointer",
                        lambda _, box, *args, **kw: ZoomMarker(a, (440., 275.), 0.) if box == a else None)
    for detail in (True, False):
        names.reverse()
        player = players.ScanPlayer("Maple" if known else None, "Forest", scale)
        assert bool(player.observe(view(7), None, detail=detail)) == ok
        assert player.name == ("Maple" if known or ok else None)


@pytest.mark.parametrize("scale", [.5, .75, 1.])
@pytest.mark.parametrize("color", [(79, 182, 220), (90, 225, 245), (93, 199, 244)])
def test_connected_scenery_cannot_extend_the_zoom_knob_above_the_track(scale, color):
    """The upper rail can touch a yellow path narrower than the knob."""
    for level in (7, 6, 3):
        frame = view(level, scale)
        frame[241:253, round(35 * scale):round(58 * scale)] = color
        assert zoom_fraction(frame, scale) == pytest.approx(level / 7, abs=.01)
    empty = view(None, scale)
    empty[241:403, round(35 * scale):round(58 * scale)] = color
    assert zoom_fraction(empty, scale) is None
