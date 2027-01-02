from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent import diagnostics, file_io
from maapetit.agent.action import minimap_goto as goto
from maapetit.agent.navigation import game_cache_map, minimap_bridge, nav_events
from maapetit.agent.navigation.game_cache import NavPolygon, WorldGrid
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.task_control import TaskStopped
from tests.test_minimap_goto_final_approach import _make_driver, _setup_flat_island
from tests.test_nav_events import events, read


@pytest.fixture
def trip(tmp_path, monkeypatch):
    root, grid = _setup_flat_island(tmp_path)
    start = grid.cell_to_world(4, 10)
    target = grid.cell_to_world(14, 10)
    state = SimpleNamespace(time=0.0, point=start, held=False, calls=[], root=root, target=target)
    rng = np.random.default_rng(52)
    frame = cv2.resize(rng.integers(20, 230, (60, 90, 3), dtype=np.uint8), (1280, 720))

    def locate(*args, **kwargs):
        state.time += 0.25
        return SimpleNamespace(
            x=state.point[0], y=state.point[1], yaw_deg=90.0, yaw_known=True, confidence=0.96
        )

    def move(forward, right):
        state.held = True
        state.calls.append(("move", state.time, forward, right))

    def release():
        state.held = False
        state.calls.append("release")

    def advance(seconds):
        state.time += seconds

    driver = _make_driver()
    monkeypatch.setattr(driver, "move", move)
    monkeypatch.setattr(driver, "release_all", release)
    state.runtime = SimpleNamespace(
        stopped=False,
        sleep=advance,
        log=lambda *args: None,
        capture=lambda: np.roll(frame, round(state.time * 95), axis=0),
        context=SimpleNamespace(get_node_data=lambda _: {}),
    )
    state.options = dict(
        cache_root=root / "islands",
        island_id="fin_approach_island",
        target_x=target[0],
        target_y=target[1],
        standby_sec=0,
        max_leg_sec=12,
        motion_driver=driver,
        checkpoint_density="low",
        prefer_navmesh=True,
        precision_final_approach=True,
        clock_fn=lambda: state.time,
    )
    monkeypatch.setattr(goto, "_locate_player_anchor", locate)
    monkeypatch.setattr(goto, "pitch_to_top_down", lambda *args, **kwargs: None)
    monkeypatch.setattr(goto, "has_jump_prompt", lambda *args, **kwargs: False)
    monkeypatch.setattr(game_cache_map, "mxu_config", lambda _: {})
    monkeypatch.setattr(goto, "load_player_name", lambda _: "敏感昵称")
    return state


def run_dir(trip):
    (path,) = (trip.root / "navigation/runs").iterdir()
    return path


@pytest.mark.parametrize("key", ["telemetry_root", "cache_dir", "target_X"])
def test_unknown_keyword_never_starts_navigation(trip, key):
    with pytest.raises(TypeError, match=key):
        goto.run_minimap_goto(trip.runtime, **trip.options, **{key: "typo"})
    assert not trip.calls and not (trip.root / "navigation").exists()


def test_first_snapshot_has_gps_before_any_fix(trip, monkeypatch):
    def fail_location(*args, **kwargs):
        first = read(trip.root / "runtime/minimap_state.json")
        assert first["phase"] == first["gps"]["phase"] == "locating"
        assert first["gps"]["run_id"] == run_dir(trip).name
        assert first["gps"]["map_opens"] == 0 and first["gps"]["observed_fixes"] == []

    monkeypatch.setattr(goto, "_locate_player_anchor", fail_location)
    assert goto.run_minimap_goto(trip.runtime, **trip.options).reason == "locate_failed"


@pytest.mark.parametrize("stop", [TaskStopped, GameWindowClosed])
def test_stop_during_initial_manifest_closes_run_before_input(trip, monkeypatch, stop):
    write = file_io.write_json
    error = stop("cancelled")

    def interrupt(path, data, **kwargs):
        if path.name == "manifest.json":
            raise error
        write(path, data, **kwargs)

    monkeypatch.setattr(file_io, "write_json", interrupt)
    with pytest.raises(stop) as caught:
        goto.run_minimap_goto(trip.runtime, **trip.options)
    assert caught.value is error and not trip.calls
    (last,) = events(run_dir(trip))
    assert last["event"] == "Stopped"
    assert read(run_dir(trip) / "summary.json")["outcome"] == "Stopped"


def test_telemetry_preserves_motion_and_return_value(trip):
    start = trip.point

    def advance(seconds):
        trip.time += seconds
        if trip.time > 0.8 and trip.held:
            trip.point = trip.target

    def drive(enabled):
        trip.time, trip.point = 0.0, start
        trip.calls.clear()
        result = goto.run_minimap_goto(trip.runtime, **trip.options, telemetry_enabled=enabled)
        assert result.succeeded and not trip.held
        return result, trip.time, trip.calls.copy()

    trip.runtime.sleep = advance
    assert drive(False) == drive(True)


@pytest.mark.parametrize("signal", ["exception", "flag"])
def test_retarget_then_stop_keeps_last_confirmed_arrival(trip, monkeypatch, signal):
    x, y = trip.point
    trip.options.update(target_x=x, target_y=y, standby_sec=2.0)
    trip.point = (x + 3.0, y)
    command = dict(seq=1, island_id="", x=trip.target[0], y=trip.target[1])

    def advance(seconds):
        if trip.time > 0.8 and trip.held:
            if signal == "exception":
                raise TaskStopped("second leg")
            trip.runtime.stopped = True
        trip.time += seconds

    trip.runtime.sleep = advance
    monkeypatch.setattr(goto, "read_minimap_nav_target", lambda _: command if trip.time > 0.9 else None)
    if signal == "exception":
        with pytest.raises(TaskStopped, match="second leg"):
            goto.run_minimap_goto(trip.runtime, **trip.options)
    else:
        assert goto.run_minimap_goto(trip.runtime, **trip.options).reason == "ok"
    root = run_dir(trip)
    summary = read(root / "summary.json")
    assert summary["reachedTargets"] == 1 and summary["planCount"] == 2
    assert read(root / "plan.json")["goalPx"] == list(trip.target)
    assert summary["arrivalErrorCells"] == pytest.approx(3 / 32)
    assert summary["outcome"] == events(root)[-1]["outcome"] == "Stopped"


def test_real_navmesh_chord_and_final_fix(trip, monkeypatch):
    world = WorldGrid(gx_min=320, gz_min=128, width=20, height=20, meters_per_cell=0.6)
    points = [world.continuous_cell_to_world(x, y) for x, y in [(1, 19), (19, 19), (19, 1), (1, 1)]]
    graph = goto.NavMeshGraph.from_polygons([NavPolygon(tuple((x, 0.0, z) for x, z in points), flags=1)])
    monkeypatch.setattr(goto, "_try_load_navmesh_graph", lambda *args, **kwargs: graph)
    trip.runtime.context.get_node_data = lambda node: (
        {"action": "Custom", "custom_action_param": {"enabled": True}}
        if node == "MaaPetit_GameCacheRead"
        else {}
    )

    def advance(seconds):
        trip.time += seconds
        if trip.time > 0.8 and trip.held:
            trip.point = trip.target

    trip.runtime.sleep = advance
    result = goto.run_minimap_goto(trip.runtime, **trip.options)
    assert result.succeeded and result.final_xy == trip.target
    path = run_dir(trip)
    manifest = read(path / "manifest.json")
    plan = read(path / "plan.json")
    summary = read(path / "summary.json")
    log = events(path)
    assert manifest["allowGameCache"] and manifest["preferNavmesh"] and manifest["precisionFinalApproach"]
    assert plan["planner"] == "navmesh_ssfa" and plan in log
    assert log[-1]["event"] == "Stopped" and log[-1]["outcome"] == "Arrived"
    assert [e["ordinal"] for e in log] == list(range(1, len(log) + 1))
    assert all(e["run"] == manifest["runId"] == path.name for e in log)
    segments = [e for e in log if e["event"] == "GroundSegment"]
    assert segments and segments[0]["mode"] == "chord"
    assert summary["movingActiveMs"] == sum(e["effectiveMoveMs"] for e in segments) > 0
    assert summary["totalExecutedM"] == sum(e["executedM"] for e in segments)
    assert summary["fixCount"] == summary["mapOpens"] == 2
    assert summary["mapObservationActiveMs"] == summary["mapObservationWallMs"] == 500
    assert summary["wallElapsedMs"] == summary["activeElapsedMs"] == round(trip.time * 1000)
    assert log[-1]["wallMs"] == log[-1]["activeMs"] == summary["activeElapsedMs"]
    assert manifest["islandId"] == summary["islandId"] == nav_events.hash_island_id(trip.options["island_id"])
    assert summary["arrivalErrorCells"] == 0 and not summary["diagnosticsIncomplete"]
    gps = read(trip.root / "runtime/minimap_state.json")["gps"]
    assert gps["phase"] == "idle" and gps["observed_fixes"][-1]["reason"] == "final"
    for f in path.iterdir():
        assert "敏感昵称" not in f.read_text(encoding="utf-8")


def test_stall_probes_and_projects_dynamic_barrier(trip, monkeypatch):
    frame = trip.runtime.capture()
    trip.runtime.capture = lambda: frame
    save = diagnostics.save_image

    def save_released(path, image, *, full_frame):
        assert not trip.held and full_frame
        return save(path, image, full_frame=full_frame)

    monkeypatch.setattr(diagnostics, "save_image", save_released)
    result = goto.run_minimap_goto(trip.runtime, **trip.options)
    assert not result.succeeded
    path = run_dir(trip)
    summary = read(path / "summary.json")
    probes = [e for e in events(path) if e["event"] == "AirWallProbe"]
    assert summary["airWallProbeCount"] == len(probes) > 0
    assert 0 < summary["keyframeCount"] <= 12
    gps = read(trip.root / "runtime/minimap_state.json")["gps"]
    # A second collision updates the matching wall in place.
    walls = {(w["x"], w["y"]): w for w in gps["dynamic_barriers"]}
    latest = {tuple(p["barrierCenterPx"]): p for p in probes if p["barrierCenterPx"] is not None}
    assert walls and walls.keys() == latest.keys()
    for center, wall in walls.items():
        assert wall["kind"] == latest[center]["barrierKind"]
        assert wall["hits"] == latest[center]["hits"]


@pytest.mark.parametrize("stop", [TaskStopped, GameWindowClosed])
def test_release_precedes_summary_and_close(trip, monkeypatch, stop):
    original = file_io.write_json
    error = stop("敏感昵称 Uid_987654321")

    def track(path, data, **kwargs):
        if path.name == "summary.json":
            trip.calls.append("summary")
        if path.name == "minimap_state.json" and not data["active"]:
            trip.calls.append("closed")
        original(path, data, **kwargs)

    def interrupt(seconds):
        if trip.time > 0.7 and trip.held:
            trip.calls.append("interrupt")
            raise error
        trip.time += seconds

    monkeypatch.setattr(file_io, "write_json", track)
    monkeypatch.setattr(minimap_bridge, "write_json", track)
    trip.runtime.sleep = interrupt
    with pytest.raises(stop) as caught:
        goto.run_minimap_goto(trip.runtime, **trip.options)
    assert caught.value is error
    assert trip.calls[-3:] == ["release", "summary", "closed"]
    assert trip.calls.index("interrupt") < len(trip.calls) - 3
    segment, stop_event = events(run_dir(trip))[-2:]
    assert segment["event"] == "GroundSegment" and segment["interrupted"]
    assert segment["executedM"] is None and stop_event["outcome"] == "Stopped"
    assert "987654321" not in (run_dir(trip) / "summary.json").read_text()


def test_default_cache_off_and_disabled_telemetry(trip, monkeypatch, tmp_path):
    probes = []

    def forbid(*args, **kwargs):
        probes.append(args)
        raise AssertionError("Unexpected LocalLow read")

    monkeypatch.setattr(goto, "_try_load_navmesh_graph", forbid)
    monkeypatch.setattr(goto, "_build_grid_from_game_cache", forbid)
    monkeypatch.setattr(game_cache_map, "_discover_distinct_cache_uids", forbid)
    for name in ("stat", "open", "iterdir", "glob"):
        original = getattr(Path, name)

        def monitor(path, *args, _original=original, **kwargs):
            if "locallow" in str(path).lower():
                forbid(path)
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(Path, name, monitor)
    trip.point = trip.target
    trip.options.update(game_cache_root=tmp_path / "LocalLow")
    assert goto.run_minimap_goto(trip.runtime, **trip.options).succeeded
    manifest = read(run_dir(trip) / "manifest.json")
    assert manifest["allowGameCache"] is False and manifest["cachePolicySource"] == "global_off"
    assert not probes
    disabled = tmp_path / "disabled"
    assert goto.run_minimap_goto(
        trip.runtime, **trip.options, telemetry_enabled=False, telemetry_dir=disabled
    ).succeeded
    assert not disabled.exists()
    assert "gps" not in read(trip.root / "runtime/minimap_state.json")


def test_early_exit_and_unwritable_telemetry(trip, tmp_path):
    result = goto.run_minimap_goto(trip.runtime, cache_root=trip.root, clock_fn=lambda: trip.time)
    assert result.reason == "no_target"
    assert events(run_dir(trip))[-1]["reason"] == "no_target"
    blocked = tmp_path / "file"
    blocked.touch()
    trip.point = trip.target
    assert goto.run_minimap_goto(trip.runtime, **trip.options, telemetry_dir=blocked).succeeded


def test_continuous_step(trip, monkeypatch):
    trip.options.update(fixed_camera=False)
    write = nav_events.NavRunWriter.event
    held_during_write = []

    def track(*args):
        held_during_write.append(trip.held)
        write(*args)

    monkeypatch.setattr(nav_events.NavRunWriter, "event", track)

    def advance(seconds):
        trip.time += seconds
        if trip.time > 1.2 and trip.held:
            trip.runtime.stopped = True

    trip.runtime.sleep = advance
    goto.run_minimap_goto(trip.runtime, **trip.options)
    log = events(run_dir(trip))
    segment = next(e for e in log if e["event"] == "GroundSegment")
    assert segment["mode"] == "continuous" and segment["effectiveMoveMs"] > 0
    assert log[-1]["outcome"] == "Stopped"
    assert not any(held_during_write)
    distance = sum(e["executedM"] for e in log if e["event"] == "GroundSegment")
    gps = read(trip.root / "runtime/minimap_state.json")["gps"]
    assert gps["open_loop_dist_m"] == pytest.approx(distance)
    assert log[-2]["openLoopDistM"] == pytest.approx(distance)


@pytest.mark.parametrize("fixed", [True, False])
@pytest.mark.parametrize("interrupt", [True, False])
def test_planned_jump(trip, monkeypatch, fixed, interrupt):
    start = trip.point
    goal = (start[0] + 32, start[1])
    trip.options.update(target_x=goal[0], target_y=goal[1], fixed_camera=fixed)
    path = goto.WeightedPath(
        (goto.WeightedWaypoint(*start), goto.WeightedWaypoint(*goal, jump=True)), 1, True
    )
    monkeypatch.setattr(goto, "weighted_astar_plan", lambda *args, **kwargs: path)
    monkeypatch.setattr(goto, "has_jump_prompt", lambda *args, **kwargs: True)

    def tap(*args, **kwargs):
        trip.point = goal
        return True

    monkeypatch.setattr(goto.JumpThrottler, "try_jump", tap)

    def advance(seconds):
        trip.time += seconds
        if trip.point == goal:
            if interrupt:
                raise TaskStopped("after tap")
            if not fixed:
                trip.runtime.stopped = True

    trip.runtime.sleep = advance
    if interrupt:
        with pytest.raises(TaskStopped, match="after tap"):
            goto.run_minimap_goto(trip.runtime, **trip.options)
    else:
        goto.run_minimap_goto(trip.runtime, **trip.options)
    log = events(run_dir(trip))
    (jump,) = [e for e in log if e["event"] == "Jump"]
    assert jump["promptVisible"] and jump["issued"] and not trip.held
    assert jump["succeeded"] == (not interrupt)
    assert jump["wpIndex"] == 1 and jump["elapsedActiveMs"] > 0
    assert jump["startPx"] == list(start)
    if interrupt:
        assert jump["reason"] == "interrupted" and log[-1]["outcome"] == "Stopped"
    else:
        assert jump["startPx"] != jump["endPx"]
    assert read(run_dir(trip) / "summary.json")["jumpCount"] == 1


def test_stop_flag_during_first_observation_preserves_legacy_reason(trip, monkeypatch):
    def stop(*args, **kwargs):
        trip.runtime.stopped = True

    monkeypatch.setattr(goto, "_locate_player_anchor", stop)
    result = goto.run_minimap_goto(trip.runtime, **trip.options)
    assert result.reason == "locate_failed"
    assert read(run_dir(trip) / "summary.json")["outcome"] == "Stopped"


@pytest.mark.parametrize("issued", [True, False])
def test_prompt_only_jump_counts_input_once_without_claiming_landing(trip, monkeypatch, issued):
    trip.options.update(fixed_camera=False)
    monkeypatch.setattr(goto, "has_jump_prompt", lambda *a, **kw: True)

    def tap(*args, **kwargs):
        trip.runtime.stopped = True
        return issued

    monkeypatch.setattr(goto.JumpThrottler, "try_jump", tap)
    goto.run_minimap_goto(trip.runtime, **trip.options)
    jumps = [event for event in events(run_dir(trip)) if event["event"] == "Jump"]
    assert len(jumps) == int(issued)
    if issued:
        assert jumps[0]["reason"] == "tap_only" and not jumps[0]["succeeded"]


def test_failed_observation_preserves_legacy_result(trip, monkeypatch):
    monkeypatch.setattr(goto, "_locate_player_anchor", lambda *a, **kw: None)
    result = goto.run_minimap_goto(trip.runtime, **trip.options)
    assert result.reason == "locate_failed" and not result.succeeded
    attempt, stop = events(run_dir(trip))
    assert attempt["event"] == "MapObservation" and not attempt["located"]
    assert stop["outcome"] == "Failed" and stop["finalPx"] is None
    assert read(run_dir(trip) / "summary.json")["fixCount"] == 0


def test_idle_snapshot_io_error_keeps_arrival(trip, monkeypatch):
    write = minimap_bridge.write_json

    def fail_close(path, payload):
        if not payload["active"]:
            raise PermissionError("Uid_987654321")
        write(path, payload)

    trip.point = trip.target
    monkeypatch.setattr(minimap_bridge, "write_json", fail_close)
    assert goto.run_minimap_goto(trip.runtime, **trip.options).succeeded
    summary = read(run_dir(trip) / "summary.json")
    assert summary["diagnosticsIncomplete"] and summary["lastWriteError"] == "SnapshotWriteError"
    assert len([e for e in events(run_dir(trip)) if e["event"] == "Stopped"]) == 1
