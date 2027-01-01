"""A picture export must not inherit the ordinary node and environment report."""
from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from maapetit.agent import registration, telemetry
from maapetit.agent.action import _island_stitch as stitch, island_map
from maapetit.agent.task_control import TaskStopped


@pytest.fixture
def receiver(tmp_path, monkeypatch):
    posted, profiles = [], []

    class SynchronousThread:
        def __init__(self, *, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    def emit(kind, data):
        return telemetry.emit_event(kind, data, quota_path=tmp_path / "quota.json", fallback_client_id_path=None)

    monkeypatch.setenv("PI_MAAPETIT_TELEMETRY_URL", "https://example.invalid/telemetry/events")
    monkeypatch.setenv("PI_MAAPETIT_USAGE_TELEMETRY", "1")
    monkeypatch.setenv("PI_MAAPETIT_COASTAL_SAMPLES", "1")
    monkeypatch.setenv("PI_MAAPETIT_DEV_MODE", "0")
    monkeypatch.setattr(registration, "emit_event", emit)
    monkeypatch.setattr(registration, "emit_env_profile_once", lambda **kwargs: profiles.append(kwargs))
    monkeypatch.setattr(registration, "task_session", lambda *args: nullcontext(None))
    monkeypatch.setattr(telemetry, "threading", SimpleNamespace(Thread=SynchronousThread))
    monkeypatch.setattr(telemetry, "_post_event", lambda url, body, *args: posted.append(json.loads(body)))
    frame = np.full((720, 1280, 3), 128, np.uint8)
    runtime = SimpleNamespace(
        stopped=False, log=lambda *args: None, capture=lambda: frame,
        controller=SimpleNamespace(resolution=(1600, 900)),
        frame_viewport=SimpleNamespace(frame_size=(1280, 720), content_size=(1280, 720)),
    )
    monkeypatch.setattr(island_map, "Runtime", lambda context: runtime)
    monkeypatch.setattr(stitch, "default_islands_cache_root", lambda: tmp_path)
    monkeypatch.setattr(island_map, "MapViewSession", lambda: SimpleNamespace(
        open=lambda rt: nullcontext(frame), is_visible=lambda *a, **kw: True,
    ))

    def compose():
        telemetry.record_task_metrics(path=str(tmp_path), details="private", uid="123456789")
        return frame[:40, :40], {"origins": [[140, 80]], "median_residual_px": 1.62, "rechecked": [[1, 3]]}

    monkeypatch.setattr(stitch, "_capture_flat", lambda *args: compose)
    monkeypatch.setattr(stitch, "_capture_hd", lambda *args: compose)
    return posted, profiles


def run(params):
    argv = SimpleNamespace(node_name="private node name", custom_action_param=json.dumps(params))
    context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=None),
                              run_task=lambda *_: None, get_node_data=lambda _: None)
    return island_map.IslandMapInitAction().run(context, argv)


@pytest.mark.parametrize("switch, usage, dev", [
    (None, "1", "0"), (False, "1", "0"), ("true", "1", "0"), (1, "1", "0"),
    (True, None, "0"), (True, "", "0"), (True, "0", "0"), (True, "1", "1"),
])
def test_no_summary_without_both_switches(tmp_path, monkeypatch, receiver, switch, usage, dev):
    posted, profiles = receiver
    monkeypatch.setenv("PI_MAAPETIT_DEV_MODE", dev)
    if usage is None:
        monkeypatch.delenv("PI_MAAPETIT_USAGE_TELEMETRY")
    else:
        monkeypatch.setenv("PI_MAAPETIT_USAGE_TELEMETRY", usage)
    params = {"map_source": "stitch_hd"}
    if switch is not None:
        params["share_stitch_quality"] = switch
    assert run(params)
    assert not posted and not profiles and not (tmp_path / "quota.json").exists()


@pytest.mark.parametrize("source", ["stitch_hd", "stitch_flat"])
@pytest.mark.parametrize("outcome", ["completed", "failed", "stopped"])
def test_only_fixed_coarse_values_reach_the_wire(tmp_path, monkeypatch, receiver, source, outcome):
    posted, profiles = receiver
    if outcome != "completed":
        def fail(*args):
            exc = TaskStopped if outcome == "stopped" else ValueError
            raise exc("private reason and path " + str(tmp_path))

        monkeypatch.setattr(stitch, "_publish", fail)
    assert run({"map_source": source, "share_stitch_quality": True}) == (outcome == "completed")
    [event] = posted
    assert not profiles
    assert set(event) == {"kind", "version", "client", "data"}
    assert event["kind"] == "task_summary"
    assert event["data"].pop("duration_s") % 10 == 0
    assert event["data"] == {
        "action": "maapetit.island_map_init", "outcome": outcome, "early_stop": outcome == "stopped",
        "metrics": {
            "stitch_mode": "hd" if source == "stitch_hd" else "flat",
            "stitch_phase": "saved" if outcome == "completed" else "save",
            "stitch_residual": "1to2", "stitch_rechecked": True,
        },
    }


def test_other_map_sources_keep_their_standard_report(monkeypatch, receiver):
    posted, profiles = receiver
    monkeypatch.setattr(island_map, "run_island_map_init", lambda *a, **kw: SimpleNamespace(succeeded=True))
    assert run({"map_source": "pano", "share_stitch_quality": False})
    assert len(profiles) == 1 and posted[0]["data"]["node"] == "private node name"


@pytest.mark.parametrize("median, expected", [(.999, "lt1"), (1., "1to2"), (2., "ge2"), (float("nan"), None)])
def test_hd_fit_buckets_and_untrusted_metrics(monkeypatch, receiver, median, expected):
    with telemetry.telemetry_scope() as metrics:
        stitch._record_fit({"residual_median_px": median, "overlap_rechecks": [1]})
        telemetry.record_task_metrics(stitch_phase="private", unrelated="private")
    argv = SimpleNamespace(custom_action_param={"map_source": "stitch_hd", "share_stitch_quality": True})
    actual = stitch.map_summary(argv, metrics)
    result = {"stitch_mode": "hd", "stitch_rechecked": True}
    if expected:
        result["stitch_residual"] = expected
    assert actual == result


def test_only_picture_modes_offer_a_default_off_quality_switch():
    root = Path(__file__).resolve().parents[1]
    options = json.loads((root / "options/Gathering.json").read_text("utf-8"))["option"]
    name = "IslandMap_ShareStitchQuality"
    sources = {item["name"] for item in options["MapSource"]["cases"] if name in item.get("option", [])}
    assert sources == set(stitch.PICTURE_SOURCES)
    assert options[name]["default_case"] == "No"
    for case in options[name]["cases"]:
        params = case["pipeline_override"]["MaaPetit_IslandMapInit"]["custom_action_param"]
        assert params["share_stitch_quality"] is (case["name"] == "Yes")
    for lang in ("zh_cn", "zh_tw", "en_us", "ja_jp", "ko_kr"):
        words = json.loads((root / f"resource/i18n/{lang}.json").read_text("utf-8"))
        assert all(words[options[name][field][1:]] for field in ("label", "description"))
