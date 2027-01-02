from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import os
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent import diagnostics
from maapetit.agent.navigation import nav_events as nav
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.task_control import TaskStopped


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def events(path):
    return [json.loads(line) for line in (path / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def test_pause_inside_observation_and_generation_change(tmp_path, monkeypatch):
    session = SimpleNamespace(paused_seconds=9, generation=3)
    monkeypatch.setattr(nav, "active_session", lambda: session)
    now = SimpleNamespace(wall=30, active=21)
    clocks = nav.TelemetryClocks(
        lambda: now.wall,
        lambda: now.active,
        lambda: 1_700_000_000_000,
        lambda: datetime(2027, 1, 2, 12, tzinfo=UTC),
    )
    t = nav.GotoTelemetry(tmp_path, clocks=clocks)
    t.configure(
        nav.NavRunManifest(
            t.run_id,
            "minimap_goto",
            "昵称_Uid_123456789",
            "flat",
            False,
            "global_off",
            "medium",
            "grid_diff",
            True,
            True,
            True,
            (640, 640),
            32,
            6,
            0.6,
            t.started_utc,
        )
    )

    def locate():
        now.wall += 133
        session.paused_seconds += 133
        return None

    t.locate("start", None, locate, lambda x, y: 0)
    t.sync_focus_pause("navigating")
    session.generation += 1
    now.wall += 2
    now.active += 2
    t.finish("Failed", "locate_failed", 0, None)
    path = tmp_path / t.run_id
    assert path.name.startswith("20270102_120000_goto_")
    pause, attempt, generation, stop = events(path)
    assert pause["event"] == generation["event"] == "FocusPause"
    assert pause["pausedDeltaMs"] == 133000 and generation["pausedDeltaMs"] == 0
    assert attempt["event"] == "MapObservation" and not attempt["located"]
    assert stop["event"] == "Stopped"
    summary = read(path / "summary.json")
    assert [e["wallMs"] for e in events(path)] == [133000, 133000, 135000, 135000]
    assert [e["activeMs"] for e in events(path)] == [0, 0, 2000, 2000]
    assert stop["wallMs"] == summary["wallElapsedMs"] == 135000
    assert stop["activeMs"] == summary["activeElapsedMs"] == 2000
    assert summary["wallElapsedMs"] - summary["activeElapsedMs"] == summary["pausedMs"] == 133000
    assert summary["mapObservationWallMs"] == 133000 and summary["mapObservationActiveMs"] == 0
    assert summary["focusPauseCount"] == 2
    assert summary["runDirName"] == path.name
    for file in path.iterdir():
        data = file.read_text(encoding="utf-8")
        assert "昵称" not in data and "123456789" not in data and tmp_path.name not in data


def test_stop_header_and_summary_share_a_single_sample(tmp_path):
    ticks = iter(range(30, 40))
    t = nav.GotoTelemetry(tmp_path, clocks=nav.TelemetryClocks.for_run(lambda: next(ticks)))
    t.finish("Stopped", "stopped", 0, None)
    (stop,) = events(tmp_path / t.run_id)
    summary = read(tmp_path / t.run_id / "summary.json")
    assert stop["wallMs"] == stop["activeMs"] == 1000
    assert stop["wallMs"] == summary["wallElapsedMs"] == summary["activeElapsedMs"]


def test_bounded_gps_and_finite_samples():
    t = nav.GpsTrailTracker("run", 32, nav.TelemetryClocks(wall_ms_fn=lambda: 42))
    assert t.record_predicted(0, 0)
    assert not t.record_predicted(7, 0)
    assert t.record_predicted(8, 0)
    for i in range(700):
        t.record_predicted(10 * i, 4, layer=1)
        t.record_fix((i, 2), pred_xy=None, layer=1, error_cells=1, reason="final")
    for bad in (float("nan"), float("inf")):
        assert not t.record_predicted(bad, 1, force=True)
        assert t.record_fix((1, 2), pred_xy=(1, bad), layer=1, error_cells=0, reason="bad") is None
    t.set_dynamic_barriers(
        [dict(x=x, y=5, kind="point_obstacle", half_width_m=0.5, hits=2) for x in [*range(80), float("nan")]]
    )
    gps = t.to_gps_payload(phase="idle", display_layer=1, map_opens=700, open_loop_dist_m=0, paused_ms=0)
    json.dumps(gps, allow_nan=False)
    assert len(gps["predicted_trail"]) == 600 and gps["predicted_trail"][0] == [1000, 4, 1]
    assert len(gps["observed_fixes"]) == 40 and gps["observed_fixes"][0]["seq"] == 661
    assert len(gps["dynamic_barriers"]) == 64 and gps["dynamic_barriers"][0]["x"] == 16
    assert gps["last_fix_at_ms"] == 42
    assert [nav.elevation_to_layer(x) for x in (None, 0.61, 1.2, -0.6)] == [0, 1, 2, -1]


def test_motion_buffer_is_bounded_and_preserves_sample_time(tmp_path, monkeypatch):
    monkeypatch.setattr(nav, "MAX_PENDING_EVENTS", 2)
    now = 0
    telemetry = nav.GotoTelemetry(tmp_path, clocks=nav.TelemetryClocks.for_run(lambda: now))
    segment = nav.GroundSegment("continuous", 1, 2, 1, 0.5, True, False, False, 0, False, False)
    path = tmp_path / telemetry.run_id
    for now in (1, 2, 3):
        telemetry.ground(segment, SimpleNamespace(x=now, y=2, z=None))
    assert not events(path)
    telemetry.finish("Stopped", "stopped", 0, (3, 2))
    assert [e["wallMs"] for e in events(path)] == [1000, 2000, 3000]
    summary = read(path / "summary.json")
    assert summary["diagnosticsIncomplete"] and summary["lastWriteError"] == "EventBufferFull"
    assert summary["totalExecutedM"] == 3


def test_retention_keeps_current_and_non_directories(tmp_path):
    root = nav.default_nav_runs_root(tmp_path)
    runs = []
    for i in range(20):
        path = root / f"20270102_1200{i:02}_goto_a12345"
        path.mkdir(parents=True)
        runs.append(path.name)
        nav.file_io.write_json(path / "summary.json", {
            "schemaVersion": nav.NAV_TELEMETRY_SCHEMA_VERSION, "runId": path.name, "runDirName": path.name,
        })
        os.utime(path, (1000 + i, 1000 + i))
    (root / "keep").write_text("keep")
    link = root / "link"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        # Unprivileged Windows CI can lack symlink creation rights.
        assert os.name == "nt"
    writer = nav.NavRunWriter(root, "current")
    writer.finish({})
    assert {p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()} == {
        "current",
        *runs[6:],
    }
    assert (root / "keep").read_text() == "keep"
    if os.name != "nt":
        assert link.is_symlink()


def test_retention_skips_unrelated_and_unfinished_directories(tmp_path):
    names = ["photos", "empty", "20270102_120000_goto_abcdef", "20270102_120001_goto_abcdef"]
    for name in names:
        path = tmp_path / name
        path.mkdir()
        if name != "empty":
            (path / "manifest.json").write_text("{}")
            (path / "events.jsonl").touch()
            (path / "keep").write_text("keep")
        os.utime(path, (100, 100))
    nav.file_io.write_json(
        tmp_path / names[-1] / "summary.json",
        {"schemaVersion": nav.NAV_TELEMETRY_SCHEMA_VERSION, "runId": "wrong", "runDirName": names[-1]},
    )
    os.utime(tmp_path / names[-1], (100, 100))
    for i in range(16):
        name = f"20270102_1300{i:02}_goto_123456"
        writer = nav.NavRunWriter(tmp_path, name)
        writer.finish({"schemaVersion": nav.NAV_TELEMETRY_SCHEMA_VERSION, "runId": name})
    assert len(list(tmp_path.glob("20270102_13*"))) == 15
    assert (tmp_path / "empty").is_dir()
    assert all((tmp_path / name / "keep").read_text() == "keep" for name in names if name != "empty")


@pytest.mark.parametrize("size", [None, (1920, 1200), (2520, 1080)])
def test_bounded_full_frame_jpegs(tmp_path, monkeypatch, size):
    session = SimpleNamespace(capture_size=size)
    monkeypatch.setattr(nav, "active_session", lambda: session)
    monkeypatch.setattr("maapetit.agent.task_control.active_session", lambda: session)
    frame = np.full((720, 1280, 3), 255, dtype=np.uint8)
    writer = nav.NavRunWriter(tmp_path, "run")
    for _ in range(14):
        writer.keyframe("stall", frame)
    writer.finish({})
    root = tmp_path / "run"
    files = sorted((root / "frames").glob("*.jpg"))
    assert read(root / "frames/index.json")["frames"] == [f.name for f in files]
    assert len(files) == read(root / "summary.json")["keyframeCount"] == 12
    decoded = cv2.imdecode(np.frombuffer(files[0].read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert decoded[360, 640].min() == 255 and frame.min() == 255
    for x, y, w, h in diagnostics.uid_boxes(1280, 720, size):
        assert decoded[y : y + h, x : x + w].max() == 0


@pytest.mark.parametrize("error", [PermissionError, ValueError, TypeError, TaskStopped, GameWindowClosed])
def test_io_boundary(tmp_path, monkeypatch, error):
    writer = nav.NavRunWriter(tmp_path, "run")
    exc = error(r"Uid_123456789 'C:\Users\Player Name (123)\私密目录\昵称.jpg'")

    def fail(*args, **kwargs):
        raise exc

    with monkeypatch.context() as patch:
        patch.setattr(nav.file_io, "write_json", fail)
        if error in (TaskStopped, GameWindowClosed):
            with pytest.raises(error) as caught:
                writer.manifest({})
            assert caught.value is exc
        else:
            writer.manifest({})
            assert writer.diagnostics_incomplete
    writer.finish({})
    summary = read(tmp_path / "run/summary.json")
    assert summary["lastWriteError"] in ("", error.__name__)
    assert summary["diagnosticsIncomplete"] == (error not in (TaskStopped, GameWindowClosed))


def test_unwritable_root_and_concurrent_ordinals(tmp_path):
    blocked = tmp_path / "readonly"
    blocked.touch()
    writer = nav.NavRunWriter(blocked, "run")
    writer.event("Stopped", 1, 1, {})
    writer.finish({})
    assert writer.diagnostics_incomplete
    writer = nav.NavRunWriter(tmp_path, "parallel")
    writer.event("GroundSegment", 1, 1, {"bad": float("nan")})
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: writer.event("FocusPause", i, i, {}), range(50)))
    writer.finish({})
    assert [e["ordinal"] for e in events(tmp_path / "parallel")] == list(range(1, 51))
    assert writer.diagnostics_incomplete
