"""Island actions must reject a wrong viewport before normalizing or sending input."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent import game_view, task_control
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.navigation.minimap_bridge import MapBuildProgress


def frame(width, height):
    return np.zeros((height, width, 3), np.uint8)


def test_integer_aspect_on_both_sides_of_capture():
    # One pixel off in either dimension must never round into the accepted set.
    for unit in (40, 45, 80, 100, 120, 160, 240, 480):
        exact = 16 * unit, 9 * unit
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            size = exact[0] + dx, exact[1] + dy
            for native, capture in ((size, (1280, 720)), ((1920, 1080), size)):
                # No allocation for 8K perturbations.
                image = np.broadcast_to(np.uint8(0), (capture[1], capture[0], 3))
                if dx or dy:
                    with pytest.raises(game_view.GameFrameSizeError, match="16:9"):
                        game_view.parse_island_frame(image, native)
                else:
                    view, source = game_view.parse_island_frame(image, native)
                    assert source is image and view.content_size == capture
                    assert view.horizontal_scale == view.vertical_scale == 1
                    assert view.to_capture_hud(640, 360) == (capture[0] // 2, capture[1] // 2)


@pytest.mark.parametrize("native,capture", [
    ((1680, 1050), (1152, 720)),  # Real 16:10 failure
    ((1680, 1050), (1280, 720)),  # Masked by an upstream resizer
    ((1600, 900), (1152, 720)), ((1920, 1057), (1308, 720)),
    ((2560, 1080), (1707, 720)), ((1366, 768), (1280, 720)),
    ((1280, 720), (1280, 748)), ((0, 0), (1280, 720)), ((-16, -9), (1280, 720)),
])
def test_no_titlebar_crop_letterbox_or_aspect_tolerance(native, capture):
    image = frame(*capture)
    image[40:-40, 60:-60] = 120
    with pytest.raises(game_view.GameFrameSizeError, match="16:9") as exc:
        game_view.parse_island_frame(image, native)
    error = str(exc.value)
    assert f"{capture[0]}×{capture[1]}" in error
    if min(native) > 0:
        assert f"{native[0]}×{native[1]}" in error


class CaptureController:
    """The controller can report its original size only after a fresh successful shot."""

    def __init__(self, native, capture):
        self.native = native
        self.cached_image = frame(*capture)
        self.requests = 0

    @property
    def resolution(self):
        assert self.requests
        if self.native is None:
            raise OSError("controller unavailable")
        return self.native

    def post_screencap(self):
        self.requests += 1
        return SimpleNamespace(done=True, succeeded=True, wait=lambda: None)


def context_for(controller):
    tasker = SimpleNamespace(controller=controller, stopping=False, post_stop=Mock())
    return SimpleNamespace(tasker=tasker, get_node_data=lambda _: {}, run_task=Mock())


@pytest.mark.parametrize("native", [(1680, 1050), (1601, 900), None])
def test_map_rejection_is_terminal_and_reports_a_failed_scan(monkeypatch, tmp_path, native):
    controller = CaptureController(native, (1280, 720))
    ctx = context_for(controller)
    with task_control.task_session(ctx, 17) as session:
        monkeypatch.setattr(session, "wait", Mock())
        monkeypatch.setattr(task_control, "write_message", Mock())
        runtime = Runtime(ctx, island_map=True)
        keys = Mock()
        session.register(keys)

        def save_after_release(*args, **kwargs):
            keys.release.assert_called_once()
            assert session.stopped()

        monkeypatch.setattr(session.evidence, "save", save_after_release)
        with pytest.raises(task_control.TaskStopped, match="16:9"), MapBuildProgress(tmp_path / "islands"):
            runtime.capture()
        assert session.stopped() and runtime.frame_viewport is None
        assert controller.requests == 1
        # A task-wide stop races the failed action and reports success to Maa.
        ctx.tasker.post_stop.assert_not_called()
        keys.release.assert_called_once()
        assert "16:9" in str(ctx.run_task.call_args)
    final = json.loads((tmp_path / "runtime/minimap_state.json").read_text("utf-8"))
    assert final["phase"] == "failed" and not final["active"]
    assert final["scan"]["reason"] == "MapResolutionUnsupported"
    assert final["progress"]["done"] == 0


@pytest.mark.parametrize("bad_frame", [None, np.empty((0, 0, 3), np.uint8), np.zeros((720, 1280), np.uint8)])
def test_missing_or_invalid_capture_never_reuses_a_good_viewport(bad_frame):
    controller = CaptureController((1920, 1080), (1280, 720))
    runtime = Runtime(context_for(controller), island_map=True)
    runtime.capture()
    controller.cached_image = bad_frame
    with pytest.raises(game_view.GameFrameSizeError, match="1920×1080"):
        runtime.capture(stop_on_bad_frame=False)
    assert runtime.frame_viewport is None


def test_resize_behind_unchanged_capture_cannot_pass_as_valid():
    controller = CaptureController((1600, 900), (1280, 720))
    runtime = Runtime(context_for(controller), island_map=True)
    assert runtime.capture() is controller.cached_image
    assert runtime.viewport.native_size == (1600, 900)
    assert runtime.viewport.frame_size == (1280, 720)
    controller.native = (1601, 900)
    with pytest.raises(game_view.GameFrameSizeError, match="1601×900"):
        runtime.capture()
    assert runtime.frame_viewport is None


@pytest.fixture
def nav_input(monkeypatch):
    from maapetit.agent.next.l1.runtime_adapter import runtime_nav_input

    monkeypatch.setattr("maapetit.agent.navigation.controller.ForegroundInput",
                        Mock(return_value=SimpleNamespace(held=set())))
    return runtime_nav_input


def test_late_motion_sample_is_discarded_after_reading_the_game_size(monkeypatch, nav_input):
    from maapetit.agent.next.l1 import runtime_adapter

    clock = SimpleNamespace(ms=0)
    monkeypatch.setattr(runtime_adapter, "time", SimpleNamespace(perf_counter_ns=lambda: clock.ms * 1_000_000))

    class DelayedSize(CaptureController):
        @property
        def resolution(self):
            clock.ms = 50
            return super().resolution

    controller = DelayedSize((1600, 900), (1280, 720))
    lease = nav_input(context_for(controller))
    assert lease.capture_motion_frame(50) is None
    assert clock.ms == 50 and controller.requests == 1


def test_resize_during_diagnostic_capture_propagates_the_safety_stop(monkeypatch, tmp_path, nav_input):
    from maapetit.agent.next.l2.nav_localizer import NavPerceptionBus

    controller = CaptureController((1600, 900), (1280, 720))
    ctx = context_for(controller)
    with task_control.task_session(ctx, 19) as session:
        monkeypatch.setattr(session, "wait", Mock())
        monkeypatch.setattr(session.evidence, "save", Mock())
        monkeypatch.setattr(task_control, "write_message", Mock())
        monkeypatch.setattr("maapetit.agent.navigation.nav_evidence._enabled", lambda: True)
        bus = NavPerceptionBus(nav_input(ctx))
        bus.begin_session(lambda: None)
        bus.record_frames(tmp_path)
        controller.native = (1601, 900)
        with pytest.raises(task_control.MapFrameRejected, match="1601×900"):
            bus.checkpoint("arrived")
        assert controller.requests == 2
        ctx.tasker.post_stop.assert_not_called()


def test_unrelated_runtime_keeps_its_display_support():
    controller = CaptureController((1680, 1050), (1152, 720))
    controller.cached_image.fill(120)
    runtime = Runtime(context_for(controller))
    assert runtime.capture().shape == (720, 1280, 3)
    assert runtime.viewport.frame_size == (1152, 720)
    assert runtime.viewport.vertical_scale == pytest.approx(.9)


@pytest.mark.parametrize("mode", ["pano", "visual", "flat", "flat_cache", "update", "locate", "minimap", "calibrate", "coastal"])
def test_live_actions_stop_before_ocr_or_input(tmp_path, monkeypatch, mode):
    from maapetit.agent.action import coastal_route_test, island_map, map_player_locate, minimap_goto, motion_calibrate_action
    from maapetit.agent.navigation.cache_access import CacheAccess
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.game_cache import GameCacheSet

    controller = CaptureController((1680, 1050), (1152, 720))
    ctx = context_for(controller)
    store = IslandCacheStore(tmp_path / "islands")
    monkeypatch.setattr(island_map, "IslandCacheStore", lambda _: store)
    monkeypatch.setattr(coastal_route_test, "IslandCacheStore", lambda _: store)
    monkeypatch.setattr(motion_calibrate_action, "IslandCacheStore", lambda _: store)
    if mode == "flat_cache":
        # Exercise the live fallback with a valid, authorized test snapshot.
        from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings, fingerprint

        nav, layer = tmp_path / "test.nav", tmp_path / "test.bin"
        nav.write_bytes(b"mesh")
        layer.write_bytes(b"mask")
        candidate = GameCacheSet(tmp_path, "demo", 2, 1, nav, {"Beach": layer})
        monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache",
                            Mock(return_value=[candidate]))
        CacheAccess(store.root).decide("allowed")
        ScanHistory(store.root).save(ScanSettings(snapshot=fingerprint(candidate)))
    actions = {
        "update": island_map.IslandMapUpdateAction,
        "locate": map_player_locate.MapPlayerLocateAction,
        "minimap": minimap_goto.MinimapGotoAction,
        "calibrate": motion_calibrate_action.CalibrateMotionAction,
        "coastal": coastal_route_test.CoastalRouteTestAction,
    }
    action = actions.get(mode, island_map.IslandMapInitAction)()
    argv = SimpleNamespace(custom_action_param=json.dumps({"map_source": mode}))
    for method in ("click", "press_key", "scroll", "ocr"):
        monkeypatch.setattr(Runtime, method, Mock(side_effect=AssertionError(method)))
    with task_control.task_session(ctx, 18) as session:
        monkeypatch.setattr(session, "wait", Mock())
        monkeypatch.setattr(session.evidence, "save", Mock())
        monkeypatch.setattr(task_control, "write_message", Mock())
        with pytest.raises(task_control.MapFrameRejected, match="1680×1050.*1152×720"):
            action.run.__wrapped__(action, ctx, argv)
        assert controller.requests == 1
        assert session.stopped()
        ctx.tasker.post_stop.assert_not_called()
    if mode in ("pano", "flat", "flat_cache", "update"):
        state = json.loads((tmp_path / "runtime/minimap_state.json").read_text("utf-8"))
        assert state["phase"] == "failed" and state["scan"]["reason"] == "MapResolutionUnsupported"
        assert state["progress"]["done"] == 0 and not state["scan"]["cells"]


def test_exporting_a_coastal_route_alone_needs_no_capture(monkeypatch):
    from maapetit.agent.action import coastal_route_test

    controller = CaptureController((1680, 1050), (1152, 720))
    export = Mock(return_value=SimpleNamespace(succeeded=True))
    monkeypatch.setattr(coastal_route_test, "run_coastal_route_test", export)
    action = coastal_route_test.CoastalRouteTestAction()
    args = SimpleNamespace(custom_action_param='{"export_only":true}')
    assert action.run.__wrapped__(action, context_for(controller), args)
    assert controller.requests == 0 and export.call_args.kwargs["export_only"]


@pytest.mark.parametrize("size", [[1680, 1050], [1601, 900], [1366, 768], [2560, 1080]])
def test_unsupported_preview_never_suggests_gestures(tmp_path, size):
    from maapetit.agent.navigation.scan_history import ScanHistory

    catalog = ScanHistory(tmp_path / "islands").catalog(size)
    assert catalog["preview"] is None and catalog["unsupportedScreen"] == size
