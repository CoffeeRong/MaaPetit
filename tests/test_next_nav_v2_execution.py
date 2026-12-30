"""Phase 3 端到端离线测试：ReversibleCamera、StepSequenceExecutor、UnstuckService、RouteExecutor 与 NavV2 Rehearse/Live。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from maapetit.agent.navigation.jump_edges import HeightTerrain, JumpTable
from maapetit.agent.navigation.map_objects import MapObjectResult
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision, shift_overrides_rects
from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
from maapetit.agent.navigation.v2_contracts import (
    CellId,
    FixReason,
    GridPoint,
    KeyMask,
    MotionPhase,
    NavEdge,
    NavPlanError,
    PositionFix,
    RescueIntent,
    RescueText,
    RouteSegment,
    ScreenMetricProfile16x9,
    SegmentKind,
    TwinFrame,
    TwinState,
    build_nav_grid_from_weighted,
)
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid
from maapetit.agent.next.l1.nav_input import OwnershipSnapshot
from maapetit.agent.next.l2.nav_localizer import NavPerceptionBus, TwoStageMapLocalizer
from maapetit.agent.next.l3.nav_executors import (
    NavLiveDriver,
    ReversibleCamera,
    StepExecutorOptions,
    StepSequenceExecutor,
    UnstuckService,
)
from maapetit.agent.next.l3.nav_twin import MotionProfile, NavigationDigitalTwin
from maapetit.agent.next.l4.island_route import LiveRoute, IslandRouteMap, preview_route
from maapetit.agent.next.l4.nav_planner import SessionObstacleOverlay
from maapetit.agent.next.l4.nav_executor import run_desktop_route, run_nav_v2_goto


class FakeNavLease:
    """可编程模拟 L1 ``NavInputLease``，用于全离线回放验证实机状态机。"""

    def __init__(self, *, ocr_text: str = "传送至附近安全位置", prompt_seq: list[bool] | None = None) -> None:
        self.stopped = False
        self.focus_lost = False
        self.profile = ScreenMetricProfile16x9()
        self.held: set[KeyMask] = set()
        self.camera_log: list[tuple[int, int]] = []
        self.tapped_keys: list[KeyMask] = []
        self.logs: list[str] = []
        self.now_ms_val: int = 0
        self.ocr_text = ocr_text
        self._prompt_seq = list(prompt_seq or [])
        self._scroll_x = self._scroll_y = 0
        rng = np.random.default_rng(42)
        self._base_frame = rng.integers(40, 210, size=(360, 640, 3), dtype=np.uint8)

    def capture_frame(self) -> np.ndarray:
        # 每次按方向键采集帧时模拟稳定地面移动光流，避免误判卡墙
        # A hold is a combined mask, including diagonal and slow-walk keys.
        # Preserve the scroll offset between captures and while stationary.
        for keys in self.held:
            self._scroll_x += 8 * (bool(keys & KeyMask.A) - bool(keys & KeyMask.D))
            self._scroll_y += 8 * (bool(keys & KeyMask.W) - bool(keys & KeyMask.S))
        return np.roll(self._base_frame, (self._scroll_y, self._scroll_x), axis=(0, 1))

    def capture_motion_frame(self, deadline_ms: int) -> np.ndarray | None:
        return self.capture_frame() if self.now_ms_val < deadline_ms else None

    def key_down_mask(self, keys: KeyMask) -> bool:
        self.held.add(keys)
        return True

    def key_up_mask(self, keys: KeyMask) -> bool:
        self.held.discard(keys)
        return True

    def tap_key_mask(self, keys: KeyMask, hold_ms: float = 55.0) -> bool:
        self.tapped_keys.append(keys)
        self.now_ms_val += int(hold_ms)
        return True

    def send_relative_camera(self, dx: int, dy: int = 0) -> bool:
        self.camera_log.append((int(dx), int(dy)))
        return True

    def tap_point_16x9(self, x_1280: int, y_720: int, *, post_delay: float = 0.25) -> bool:
        self.now_ms_val += int(post_delay * 1000)
        return True

    def read_ocr_16x9(self, roi_1280: tuple[int, int, int, int]) -> str:
        return self.ocr_text

    def wait_slice(self, seconds: float) -> None:
        self.now_ms_val += max(1, int(seconds * 1000))

    def set_calibration(self, deg_per_mouse_px: float) -> None:
        from dataclasses import replace

        if 0.02 <= float(deg_per_mouse_px) <= 0.45:
            self.profile = replace(self.profile, deg_per_mouse_px=float(deg_per_mouse_px))

    def read_ownership(self) -> OwnershipSnapshot:
        return OwnershipSnapshot(len(self.held), 0, 0, False)

    def release_all(self) -> OwnershipSnapshot:
        self.held.clear()
        return OwnershipSnapshot(0, 0, 0, False)

    def log(self, message: str) -> None:
        self.logs.append(message)

    def locate_on_map(self, pano_cache: Any, h_rect: Any, **kwargs: Any) -> Any:
        return None


class ScriptedPromptObserver:
    def __init__(self, seq: list[bool]) -> None:
        self._seq = list(seq)
        self._idx = 0

    def detect_score(self, _frame: Any) -> tuple[bool, float]:
        if self._idx < len(self._seq):
            v = self._seq[self._idx]
            self._idx += 1
        else:
            v = False
        return (v, 0.92 if v else 0.0)


class FixedLocalizer(TwoStageMapLocalizer):
    def __init__(self, bus: NavPerceptionBus, fix_point: GridPoint, layer: int = 0) -> None:
        super().__init__(bus, None)
        self._fix_point = fix_point
        self._layer = layer

    def locate(self, grid: Any, reason: FixReason, *, predicted: GridPoint | None = None) -> PositionFix:
        self.map_open_count += 1
        pt = predicted if predicted is not None else self._fix_point
        return PositionFix(
            point=pt,
            layer=self._layer,
            elevation_m=self._layer * 0.6,
            body_yaw_deg=90.0,
            error_cells=0.15,
            score=0.95,
            captured_ms=self._bus.now_ms(),
            reason=reason,
            evidence_id=f"fake_{self.map_open_count}",
        )


def _setup_island_cache(tmp_path: Path) -> tuple[Path, str]:
    cache_root = tmp_path / "cache"
    store = IslandCacheStore(cache_root / "islands")
    island_id = "nav_v2_test_island"
    pano = np.full((256, 256, 3), (80, 140, 80), dtype=np.uint8)
    cost = np.ones((16, 16), dtype=np.float32)
    tcode = np.full((16, 16), TERRAIN_FLAT, dtype=np.uint8)
    jump = np.zeros((16, 16), dtype=np.uint8)
    height = np.zeros((16, 16), dtype=np.float32)
    grid = WeightedTraversableGrid(
        cost=cost, jump_mask=jump, terrain_code=tcode, resolution_px=16, pano_w=256, pano_h=256,
        terrain=HeightTerrain(height=height, cell_meters=0.6),
    )
    meta = {
        "island_id": island_id,
        "planet_name": "测试星V2",
        "flat_rectified": True,
        "pano_w": 256,
        "pano_h": 256,
        "tile_px": 16.0,
        "grid_resolution_px": 16,
        "world_grid": {"gx_min": 320, "gz_min": 128, "width": 16, "height": 16, "meters_per_cell": 0.6},
    }
    store.save_pano(island_id, pano)
    store.save_meta(island_id, meta)
    store.save_grid(island_id, grid)
    store.save_objects(island_id, MapObjectResult())
    return cache_root, island_id


@pytest.mark.parametrize("confirmed", [False, True])
def test_map_publication_versions_static_layers_without_losing_edits(tmp_path: Path, confirmed: bool) -> None:
    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    meta = store.load_meta(cid)
    assert meta and map_revision(meta) == "legacy"
    grid = store.load_grid(cid)
    pano = store.load_pano(cid)
    assert grid is not None and pano is not None
    meta["game_cache"] = {"uid": 123, "scene": 1, "map_id": 9}
    if confirmed:
        meta["terrain_evidence"] = {"confirmed": True}
    overrides = {**store.load_overrides(cid), "excluded_ids": ["tree-1"]}
    store.save_calibration(cid, {**store.load_calibration(cid), "deg_per_mouse_px": 0.06})
    versions = set()
    for _ in range(2):
        store.publish_map(cid, pano, pano, meta, grid, MapObjectResult(), overrides, None)
        saved = store.load_meta(cid)
        assert saved and not saved.get("updating") and saved["has_terrain"]
        versions.add(map_revision(saved))
        assert (store.island_dir(cid) / "cache_terrain.png").stat().st_size > 0
        assert store.load_overrides(cid)["excluded_ids"] == ["tree-1"]
        assert store.load_calibration(cid)["deg_per_mouse_px"] == 0.06
    assert len(versions) == 2
    assert (store.resolve_import_id(cid, meta) == cid) is confirmed
    assert store.resolve_import_id(cid, {"game_cache": {**meta["game_cache"], "uid": 456}}) != cid
    assert not map_revision({**meta, "updating": True})
    edited = shift_overrides_rects({
        **overrides, "map_pins": [{"x": 20, "y": 30, "name": "码头"}],
        "nav_blocks": [[10, 10, 8, 9]],
    }, (3, -2))
    assert edited["map_pins"] == [{"x": 23, "y": 28, "name": "码头"}]
    assert edited["nav_blocks"] == [[13, 8, 8, 9]]
    assert edited["exclude_rects"] == []


def test_reversible_camera_net_dx_zero_and_no_counter_rotate_on_cancel() -> None:
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    wgrid = WeightedTraversableGrid(np.ones((8, 8), dtype=np.float32), np.zeros((8, 8), dtype=np.uint8), np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8), resolution_px=16)
    ng = build_nav_grid_from_weighted(wgrid, map_id="cam")
    twin = NavigationDigitalTwin(ng, MotionProfile(), TwinFrame(0, 0, TwinState(2.0, 2.0, 0, 0.0, 0.0, 0.0, 0.0, KeyMask.NONE, 0.0), MotionPhase.IDLE))
    cam = ReversibleCamera(bus, twin, settle_seconds=0.0)

    r_turn = cam.turn(90.0)
    assert r_turn.net_dx > 0
    assert cam.pending_depth == 1
    r_rest = cam.restore(r_turn)
    assert r_turn.net_dx + r_rest.net_dx == 0
    assert cam.pending_depth == 0
    assert cam.cumulative_net_dx == 0

    # 中途取消时不反向回转，并标记 north_trusted=False
    cam.turn(45.0)
    sent_before_cancel = len(lease.camera_log)
    lease.stopped = True
    restored = cam.restore_to_depth(0)
    assert restored == []
    assert len(lease.camera_log) == sent_before_cancel
    assert not cam.north_trusted


def test_step_sequence_executor_confirms_double_step_zero_map_opens() -> None:
    lease = FakeNavLease()
    prompt_obs = ScriptedPromptObserver([False, True, True, False, True, False])
    bus = NavPerceptionBus(lease, prompt_observer=prompt_obs, clock_ms=lambda: lease.now_ms_val)
    wgrid = WeightedTraversableGrid(np.ones((8, 8), dtype=np.float32), np.zeros((8, 8), dtype=np.uint8), np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8), resolution_px=16)
    ng = build_nav_grid_from_weighted(wgrid, map_id="step")
    twin = NavigationDigitalTwin(ng, MotionProfile(), TwinFrame(0, 0, TwinState(2.0, 2.0, 0, 0.0, 0.0, 90.0, 0.0, KeyMask.NONE, 0.0), MotionPhase.IDLE))
    step_exec = StepSequenceExecutor(bus, twin, options=StepExecutorOptions(poll_interval_s=0.02, jump_animation_s=0.1))

    seg = RouteSegment(
        kind=SegmentKind.DOUBLE_STEP,
        keys=KeyMask.D,
        edges=(
            NavEdge(CellId(2, 2, 0), CellId(3, 2, 1), 0.6, SegmentKind.SINGLE_STEP),
            NavEdge(CellId(3, 2, 1), CellId(4, 2, 2), 0.6, SegmentKind.SINGLE_STEP),
        ),
        pre_turn_ms=0.0,
        hold_ms=1800.0,
        expected_seconds=1.8,
        expected_end=TwinState(4.0, 2.0, 2, 1.2, 0.0, 90.0, 0.0, KeyMask.NONE, 0.1),
        drift_after_cells=0.1,
        can_anchor_after=False,
    )
    res = step_exec.execute_segment(seg)
    assert res.succeeded
    assert res.executed_steps == 2
    assert res.map_opens == 0
    assert len(res.triggers) == 2
    assert all(t.disappeared_confirmed for t in res.triggers)
    assert res.triggers[1].relit_confirmed
    assert twin.current.state.layer == 2
    assert lease.read_ownership().owned_keys == 0


def test_unstuck_service_nearby_and_cooling() -> None:
    lease = FakeNavLease(ocr_text="是否传送至附近安全位置")
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    wgrid = WeightedTraversableGrid(np.ones((6, 6), dtype=np.float32), np.zeros((6, 6), dtype=np.uint8), np.full((6, 6), TERRAIN_FLAT, dtype=np.uint8), resolution_px=16)
    ng = build_nav_grid_from_weighted(wgrid, map_id="u1")
    twin = NavigationDigitalTwin(ng, MotionProfile(), TwinFrame(0, 0, TwinState(2.0, 2.0, 0, 0.0, 35.0, 35.0, 0.0, KeyMask.NONE, 0.0, 35.0), MotionPhase.IDLE))
    svc = UnstuckService(bus, twin)

    r_ok = svc.unstuck(RescueIntent.NORTH_ONLY)
    assert r_ok.confirmed and r_ok.text is RescueText.NEARBY
    assert twin.current.state.camera_yaw_deg == 0.0 and twin.current.north_trusted

    lease.ocr_text = "脱离卡死冷却中，请稍后再试"
    r_cool = svc.unstuck(RescueIntent.ANY)
    assert not r_cool.confirmed and r_cool.text is RescueText.COOLING
    assert r_cool.next_probe_at_ms is not None


def test_nav_v2_rehearse_mode_zero_input_and_writes_gps_artifacts(tmp_path: Path, monkeypatch) -> None:
    cache_root, island_id = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    monkeypatch.setattr(lease, "capture_frame", lambda: pytest.fail("Offline rehearsal must not capture the game"))
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    driver = NavLiveDriver(bus)

    res = run_nav_v2_goto(
        driver,
        mode="rehearse",
        island_id=island_id,
        start_x=40.0,
        start_y=40.0,
        target_x=184.0,
        target_y=120.0,
        cache_root=cache_root / "islands",
    )
    assert res.succeeded and res.mode == "rehearse"
    assert res.map_opens == 0
    assert lease.camera_log == [] and lease.tapped_keys == []
    assert (cache_root / "islands" / island_id / "cache_terrain.png").is_file()

    snap = json.loads((cache_root / "runtime" / "minimap_state.json").read_text(encoding="utf-8"))
    assert len(snap["gps"]["predicted_trail"]) >= 2
    # 离线预演完成后应保留规划路径与目标点供悬浮小地图检视
    assert len(snap["current_path"]) >= 2
    assert snap["target_xy"] is not None
    run_dir = cache_root / "navigation" / "runs" / res.run_id
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "plan.json").is_file()
    assert (run_dir / "summary.json").is_file()


def test_nav_v2_live_mode_executes_and_drains_all_keys(tmp_path: Path) -> None:
    cache_root, island_id = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    localizer = FixedLocalizer(bus, GridPoint(2.0, 2.0), layer=0)
    driver = NavLiveDriver(bus, localizer=localizer)

    res = run_nav_v2_goto(
        driver,
        mode="live",
        island_id=island_id,
        target_x=136.0,
        target_y=40.0,
        cache_root=cache_root / "islands",
    )
    assert res.succeeded and res.mode == "live"
    assert res.completed_goals == 1
    assert res.map_opens >= 1
    assert res.owned_keys == 0 and res.owned_buttons == 0 and res.in_flight == 0

    snap = json.loads((cache_root / "runtime" / "minimap_state.json").read_text(encoding="utf-8"))
    assert len(snap["gps"]["predicted_trail"]) >= 2
    assert len(snap["gps"]["observed_fixes"]) >= 1
    summary = json.loads((cache_root / "navigation" / "runs" / res.run_id / "summary.json").read_text(encoding="utf-8"))
    assert summary["outcome"] == "Completed"
    assert summary["ownedKeys"] == 0


def test_nav_v2_stop_propagates_task_stopped_without_polluting_obstacles(tmp_path: Path) -> None:
    import pytest
    from maapetit.agent.task_control import TaskStopped

    cache_root, island_id = _setup_island_cache(tmp_path)
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    localizer = FixedLocalizer(bus, GridPoint(2.0, 2.0), layer=0)
    driver = NavLiveDriver(bus, localizer=localizer)

    orig_wait = lease.wait_slice
    steps = [0]

    def stop_mid_walk(s: float) -> None:
        orig_wait(s)
        steps[0] += 1
        if steps[0] >= 12:
            lease.stopped = True

    lease.wait_slice = stop_mid_walk  # type: ignore[method-assign]
    with pytest.raises(TaskStopped):
        run_nav_v2_goto(
            driver,
            mode="live",
            island_id=island_id,
            target_x=216.0,
            target_y=40.0,
            cache_root=cache_root / "islands",
        )
    # 取消必须释放全部按键，且绝不污染 learned_obstacles.json
    assert lease.read_ownership().owned_keys == 0
    assert not (cache_root / "navigation" / "learned_obstacles.json").exists()


def _desktop_command(island_id: str) -> dict[str, Any]:
    return {
        "session_id": "demo-1", "action": "start", "seq": 1, "island_id": island_id,
        "map_revision": "legacy", "overrides_revision": 0, "passes": 1, "return_to_start": False,
        "goals": [{"x": 104, "y": 40}, {"x": 184, "y": 40}], "start": {"x": 40, "y": 40},
    }


def _publish_route(root: Path, request: dict[str, Any]) -> None:
    from maapetit.agent.file_io import write_json
    write_json(root / "runtime" / "island_route.json", request)


def _desktop_driver(lease: FakeNavLease) -> NavLiveDriver:
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)
    return NavLiveDriver(bus, localizer=FixedLocalizer(bus, GridPoint(2.0, 2.0), layer=0))


@pytest.mark.parametrize("action", ["start", "locate"])
def test_map_resolution_failure_precedes_localization_and_input(tmp_path, action):
    from maapetit.agent.task_control import MapFrameRejected

    class WrongWindow(FakeNavLease):
        def capture_frame(self):
            raise MapFrameRejected("1680×1050")

    root, cid = _setup_island_cache(tmp_path)
    _publish_route(root, {**_desktop_command(cid), "action": action, "start": None})
    lease = WrongWindow()
    with pytest.raises(MapFrameRejected):
        run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    status = json.loads((root / "runtime/island_route_status.json").read_text("utf-8"))
    assert (status["state"], status["reason"]) == ("failed", "MapResolutionUnsupported")
    assert status["player"] is None and status["done"] == 0
    assert not lease.held and not lease.tapped_keys and not lease.camera_log


def test_locate_for_preview_observes_without_movement_or_target_file(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    command = {**_desktop_command(cid), "action": "locate", "start": None}
    _publish_route(root, command)

    class StationaryLease(FakeNavLease):
        def key_down_mask(self, keys):
            pytest.fail(f"Location attempted movement: {keys}")

    lease = StationaryLease()
    result = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    receipt = json.loads((root / "runtime" / "island_route_status.json").read_bytes())
    assert result.succeeded and result.map_opens == 1 and not result.completed_goals
    assert receipt["state"] == "located" and receipt["player"] == {"x": 40., "y": 40.}
    assert receipt["observed_at_ms"] > 0 and receipt["overrides_revision"] == 0
    assert not lease.camera_log and not lease.tapped_keys and not lease.held
    assert not (root / "runtime" / "minimap_nav_target.json").exists()
    assert not (root / "navigation" / "runs").exists()
    again = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    assert not again.succeeded and again.reason == "StaleRequest"


def test_origin_search_hint_must_belong_to_the_current_map(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    island = IslandRouteMap.load(store, cid)
    command = {**_desktop_command(cid), "start": None, "search_hint": {"x": 17, "y": 21}}
    _publish_route(root, command)
    assert LiveRoute(store, "demo-1").search_hint(island) == (17., 21.)
    for changes, reason in [
        ({"start": {"x": 12, "y": 12}}, "InvalidRoute"),
        ({"search_hint": {"x": True, "y": 21}}, "InvalidPoint"),
        ({"search_hint": {"x": island.terrain.pano_w, "y": 0}}, "InvalidPoint"),
        ({"map_revision": "old"}, "MapChanged"),
    ]:
        _publish_route(root, {**command, **changes})
        with pytest.raises(NavPlanError) as error:
            LiveRoute(store, "demo-1").search_hint(island)
        assert error.value.code == reason


def test_desktop_route_does_not_confirm_predicted_arrival(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    _publish_route(root, _desktop_command(cid))
    lease = FakeNavLease()
    bus = NavPerceptionBus(lease, clock_ms=lambda: lease.now_ms_val)

    class LostAtGoal(FixedLocalizer):
        def locate(self, grid, reason, *, predicted=None):
            return super().locate(grid, reason, predicted=predicted) if not self.map_open_count else None

    driver = NavLiveDriver(bus, localizer=LostAtGoal(bus, GridPoint(2., 2.)))
    result = run_desktop_route(driver, "demo-1", cache_root=root / "islands")
    assert not result.succeeded and result.completed_goals == 0
    assert result.reason in ("AnchorUnavailable", "ArrivalUnconfirmed")
    assert not lease.held


def test_desktop_route_previews_and_executes_all_waypoints(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    request = _desktop_command(cid)
    result = preview_route(store, request)
    assert result["count"] == 2 and result["goals"] == request["goals"]
    assert result["meters"] > 0 and result["seconds"] > 0
    border = preview_route(store, {**request, "goals": [{"x": 48, "y": 80}], "start": None})
    assert border["goals"] == [{"x": 56, "y": 88}]
    assert result["path"][-1]["x"] == 184
    assert not (root / "runtime").exists()
    _publish_route(root, request)
    lease = FakeNavLease()
    res = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=store.root)
    assert res.succeeded and res.completed_goals == 2, res
    assert not lease.held
    receipt = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
    assert receipt["state"] == "arrived" and receipt["done"] == 2 and receipt["remaining"] == 0
    assert receipt["session_id"] == "demo-1" and receipt["seq"] == 1


def test_desktop_route_fails_closed_before_input(tmp_path: Path) -> None:
    import pytest
    from maapetit.agent.navigation.v2_contracts import NavPlanError

    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    request = _desktop_command(cid)
    lease = FakeNavLease()
    for invalid, code in [
        ({"island_id": "other"}, "incomplete_cache"), ({"map_revision": "old"}, "MapChanged"),
        ({"overrides_revision": 3}, "MapChanged"), ({"goals": []}, "InvalidRoute"),
        ({"goals": [{"x": -1, "y": 0}]}, "InvalidPoint"),
        ({"goals": [{"x": 256, "y": 22}]}, "InvalidPoint"),
        ({"goals": request["goals"] * 33}, "InvalidRoute"),
        ({"prefer_stairs": "false"}, "InvalidRoute"),
    ]:
        _publish_route(root, {**request, **invalid})
        res = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=store.root)
        assert not res.succeeded and res.reason == code, res
    res = run_desktop_route(_desktop_driver(lease), "other", cache_root=store.root)
    assert not res.succeeded and res.reason == "StaleRequest"
    store.save_overrides(cid, {"revision": 1, "nav_blocks": [[96, 32, 16, 16]]})
    with pytest.raises(NavPlanError, match="MapChanged"):
        preview_route(store, request)
    request.update(overrides_revision=1)
    preview = preview_route(store, request)
    assert preview["goals"][0] != request["goals"][0]
    _publish_route(root, request)
    stopped = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=store.root)
    assert stopped.reason == "LandingChanged"
    assert not lease.camera_log and not lease.tapped_keys and not lease.held


def test_route_update_and_skip_have_versioned_receipts(tmp_path: Path) -> None:
    import pytest
    from maapetit.agent.navigation.v2_contracts import NavPlanError

    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    command = _desktop_command(cid)
    _publish_route(root, command)
    island = IslandRouteMap.load(store, cid)
    live = LiveRoute(store, "demo-1")
    live.bind(island, SessionObstacleOverlay(island.grid))
    live.start(CellId(2, 2, 0))
    assert not live.checkpoint()
    assert live.request(island.frame(CellId(2, 2, 0))).policy.prefer_stairs
    _publish_route(root, {**command, "action": "skip", "cursor": 0, "seq": 2})
    assert live.checkpoint() and live.target().cell == CellId(11, 2, 0)
    receipt = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
    assert receipt["skipped"] == 1 and receipt["remaining"] == 1
    assert not live.checkpoint()
    _publish_route(root, {**command, "action": "replace", "seq": 3, "cursor": 1, "passes": 2,
                          "return_to_start": True, "prefer_stairs": False})
    assert live.checkpoint()
    req = live.request(island.frame(CellId(2, 2, 0)))
    assert not req.policy.prefer_stairs and island.policy.prefer_stairs
    assert len(req.goals) == 6 and req.goals[-1].cell == CellId(2, 2, 0)
    _publish_route(root, {**command, "action": "skip", "seq": 4, "cursor": 0})
    assert not live.checkpoint()
    receipt = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
    assert receipt["reason"] == "WaypointChanged" and receipt["remaining"] == 6
    assert receipt["prefer_stairs"] is False
    assert receipt["pending_goals"][0] == command["goals"][0]
    store.save_meta(cid, {"map_revision": "new"})
    with pytest.raises(NavPlanError, match="MapChanged"):
        live.checkpoint()


def test_route_focus_loss_stops_without_retry_or_residual_input(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    _publish_route(root, _desktop_command(cid))
    lease = FakeNavLease()
    lease.focus_lost = True
    result = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    assert not result.succeeded and result.reason == "FocusLost"
    assert not lease.held and not (root / "navigation" / "learned_obstacles.json").exists()

def test_desktop_patrol_returns_to_live_origin_on_every_pass(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    request = {**_desktop_command(cid), "passes": 2, "return_to_start": True, "start": {"x": 72, "y": 40}}
    preview = preview_route(IslandCacheStore(root / "islands"), request)
    assert preview["count"] == 6 and preview["path"][-1]["x"] == 72
    _publish_route(root, request)
    lease = FakeNavLease()
    res = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    assert res.succeeded and res.completed_goals == 6, res
    receipt = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
    assert receipt["done"] == 6 and receipt["remaining"] == 0
    snap = json.loads((root / "runtime" / "minimap_state.json").read_text(encoding="utf-8"))
    assert abs(snap["pose"]["x"] - 40) <= 16 and not lease.held


def test_desktop_replaces_remaining_goals_after_first_arrival(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    request = _desktop_command(cid)
    _publish_route(root, request)
    lease = FakeNavLease()
    wait = lease.wait_slice
    changed = False

    def update_during_walk(seconds: float) -> None:
        nonlocal changed
        wait(seconds)
        if changed or not lease.held:
            return
        status = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
        if status["done"] == 1:
            changed = True
            _publish_route(root, {**request, "action": "replace", "seq": 2, "cursor": 1, "goals": [{"x": 104, "y": 104}]})

    lease.wait_slice = update_during_walk  # type: ignore[method-assign]
    result = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    assert changed and result.succeeded and not lease.held, result
    status = json.loads((root / "runtime" / "island_route_status.json").read_text(encoding="utf-8"))
    assert status["state"] == "arrived" and status["seq"] == 2 and status["remaining"] == 0
    snap = json.loads((root / "runtime" / "minimap_state.json").read_text(encoding="utf-8"))
    assert abs(snap["pose"]["y"] - 104) <= 16

def test_developer_target_is_bound_to_its_reviewed_map(tmp_path: Path) -> None:
    from maapetit.agent.file_io import write_json
    from maapetit.agent.navigation.minimap_bridge import default_minimap_nav_target_path

    root, cid = _setup_island_cache(tmp_path)
    target = {"seq": 1, "x": 104, "y": 40, "map_revision": "legacy", "overrides_revision": 0, "island_id": cid}
    path = default_minimap_nav_target_path(root)
    write_json(path, target)
    lease = FakeNavLease()
    driver = _desktop_driver(lease)
    assert run_nav_v2_goto(driver, mode="rehearse", cache_root=root / "islands").succeeded
    write_json(path, {**target, "overrides_revision": 1})
    assert run_nav_v2_goto(driver, mode="live", cache_root=root / "islands").reason == "MapChanged"
    assert not lease.held and not lease.tapped_keys and not lease.camera_log



def test_desktop_route_cannot_reuse_a_claimed_session(tmp_path: Path) -> None:
    root, cid = _setup_island_cache(tmp_path)
    request = _desktop_command(cid)
    _publish_route(root, request)
    result = run_desktop_route(_desktop_driver(FakeNavLease()), "demo-1", cache_root=root / "islands")
    assert result.succeeded
    receipt = root / "runtime" / "island_route_status.json"
    prior = receipt.read_bytes()
    lease = FakeNavLease()
    retry = run_desktop_route(_desktop_driver(lease), "demo-1", cache_root=root / "islands")
    assert not retry.succeeded and retry.reason == "StaleRequest"
    assert receipt.read_bytes() == prior
    assert not lease.held and not lease.camera_log and not lease.tapped_keys


def test_desktop_route_entry_only_accepts_a_session(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from maapetit.agent.next.wiring import nav_v2_goto as wiring

    runtime_input = Mock(return_value=FakeNavLease())
    submit = Mock(return_value=SimpleNamespace(succeeded=True))
    monkeypatch.setattr(wiring, "runtime_nav_input", runtime_input)
    monkeypatch.setattr(wiring, "run_desktop_route", submit)
    action = wiring.IslandRouteAction()

    def run(params):
        return action.run.__wrapped__(action, None, SimpleNamespace(custom_action_param=params))

    for invalid in [None, "[]", "{", {"route_session": 1}, {"route_session": "  "},
                    {"route_session": "demo-1", "target_x": 42}, {"mode": "live"}]:
        assert run(invalid) is False
    assert not runtime_input.called and not submit.called
    assert run('{"route_session":"demo-1"}') is True
    assert submit.call_count == 1 and submit.call_args.args[1] == "demo-1"


@pytest.mark.parametrize("phase", ["start", "queued", "consumed", "outdated"])
@pytest.mark.parametrize("boundary", ["admission", "checkpoint"])
def test_accepted_route_sequence_has_exactly_one_payload(tmp_path, phase, boundary):
    """The same sequence number cannot be repurposed, even for a rejected edit."""
    from maapetit.agent.navigation.v2_contracts import NavPlanError

    root, cid = _setup_island_cache(tmp_path)
    store = IslandCacheStore(root / "islands")
    command = _desktop_command(cid)
    _publish_route(root, command)
    island = IslandRouteMap.load(store, cid)
    live = LiveRoute(store, "demo-1")
    live.bind(island, SessionObstacleOverlay(island.grid))
    live.start(CellId(2, 2, 0))
    if phase != "start":
        command.update(action="replace", seq=2, cursor=int(phase == "outdated"), prefer_stairs=False)
        _publish_route(root, command)
        live.ensure_owner(island)
        if phase != "queued":
            assert live.checkpoint() is (phase == "consumed")
            assert live.request(island.frame(CellId(2, 2, 0))).policy.prefer_stairs is (phase != "consumed")
            assert not live.checkpoint()
    live.ensure_owner(island)
    _publish_route(root, {**command, "goals": command["goals"][::-1]})
    with pytest.raises(NavPlanError, match="StaleRequest"):
        if boundary == "admission":
            live.ensure_owner(island)
        else:
            live.checkpoint()
