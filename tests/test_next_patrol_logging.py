"""Map logging never invokes the existing tree route or overwrites its progress."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.map_objects import MapObjectResult, TreeObject
from maapetit.agent.navigation.v2_contracts import NavPlanError, ObstacleView
from maapetit.agent.next.l2.nav_perception import trunk_ahead
from maapetit.agent.next.l3.station import LoggingJob, StationResult
from maapetit.agent.next.l4.island_route import IslandRouteMap
from maapetit.agent.next.l4.nav_executor import run_map_patrol
from maapetit.agent.next.l4.patrol.plan import compile_patrol, preview_patrol
from maapetit.agent.task_control import MapFrameRejected, TaskStopped
from tests.test_next_nav_v2_execution import _setup_island_cache, FakeNavLease, _desktop_driver


def island(tmp: Path) -> tuple[IslandCacheStore, dict[str, Any]]:
    root, cid = _setup_island_cache(tmp)
    store = IslandCacheStore(root / "islands")
    store.save_objects(cid, MapObjectResult(trees=[
        TreeObject("A", 88, 72, 88, 104, "plain", False, 1, 1, (80, 64, 16, 16)),
        TreeObject("B", 168, 72, 168, 104, "fruit", True, 1, 1, (160, 64, 16, 16)),
        TreeObject("C", 168, 168, 168, 200, "plain", False, 1, 1, (160, 160, 16, 16)),
    ]))
    return store, dict(kind="logging", island_id=cid, map_revision="legacy", overrides_revision=0,
                       area=None, species="all", excluded=[], limit=0, auto_eat=False)


def save(store: IslandCacheStore, selection: dict[str, Any]) -> dict[str, Any]:
    preview = preview_patrol(store, selection)
    write_json(store.root.parent / "runtime" / ("island_" + selection["kind"] + ".json"),
               {"selection": selection, "token": preview["token"]})
    return preview


def test_preview_filters_trees_respects_personal_exclusions_and_preserves_original_files(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    cid = selection["island_id"]
    store.save_overrides(cid, {"revision": 1, "excluded_ids": ["A"], "nav_blocks": [[160, 64, 16, 16]]})
    request = {**selection, "overrides_revision": 1}

    def contents():
        return {p: p.read_bytes() for p in store.root.parent.rglob("*") if p.is_file()}

    baseline = contents()
    result = preview_patrol(store, request)
    assert [(row["id"], row["state"]) for row in result["sites"]] == [
        ("A", "excluded"), ("B", "excluded"), ("C", "pending")]
    assert result["sites"][-1]["order"] == 1 and result["meters"] > 0
    only = preview_patrol(store, {**request, "species": "fruit"})
    assert [row["id"] for row in only["sites"]] == ["B"]
    area = preview_patrol(store, {**request, "area": [140, 140, 90, 90]})
    assert [row["id"] for row in area["sites"]] == ["C"]
    assert baseline == contents()


def test_bad_area_and_map_identity_fail_closed(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    for patch in ({"area": [0, 0, -1, 2]}, {"area": [0, 0, 257, 128]}, {"limit": -2}, {"limit": True},
                  {"map_revision": "wrong"}, {"overrides_revision": 1}, {"species": "unknown"}, {"auto_eat": "yes"}):
        with pytest.raises(NavPlanError):
            preview_patrol(store, {**selection, **patch})


def test_cannot_reach_tree_on_isolated_ground(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    grid = store.load_grid(selection["island_id"])
    assert grid
    grid.cost[:, 6:8] = np.inf
    store.save_grid(selection["island_id"], grid)
    result = preview_patrol(store, {**selection, "start": {"x": 24, "y": 24}})
    assert {row["id"] for row in result["sites"] if row["state"] == "unreachable"} == {"B", "C"}


def test_patrol_chooses_a_returnable_side_before_a_preferred_dead_end(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    selection["start"] = {"x": 24, "y": 24}
    island_map = IslandRouteMap.load(store, selection["island_id"])
    first = preview_patrol(store, selection)["sites"][0]
    trap = island_map.resolve(first["stand"], frozenset(), exact=True)
    steps = frozenset((trap, edge.dst) for edge in island_map.grid.edges_by_src[trap])
    obstacles = ObstacleView(1, frozenset(), {}, steps)
    sites = compile_patrol(store, island_map, obstacles, selection).preview["sites"]
    assert len(sites) == 3 and all(site["state"] == "pending" for site in sites)
    assert sites[0]["stand"] != first["stand"]


def test_patrol_defers_an_unavoidable_one_way_descent(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    selection["start"] = {"x": 136, "y": 72}
    island_map = IslandRouteMap.load(store, selection["island_id"])
    # Only A lies west of the ledge. A drop to the west cannot be climbed back up.
    steps = frozenset((cell, edge.dst) for cell, edges in island_map.grid.edges_by_src.items()
                      for edge in edges if cell.col < 8 <= edge.dst.col)
    obstacles = ObstacleView(1, frozenset(), {}, steps)
    plan = compile_patrol(store, island_map, obstacles, selection)
    assert len(plan.visits) == 3 and plan.visits[-1].id == "A"


def test_patrol_consumes_reviewed_stations_with_a_fresh_fix_between_visits(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    preview = save(store, {**selection, "excluded": ["C"]})
    job = Mock()
    job.visit.side_effect = (StationResult("done", swings=3, picked=True), StationResult("skipped", "TreeNotVisible"))
    lease = FakeNavLease()
    driver = _desktop_driver(lease)
    assert run_map_patrol(driver, "logging", job, cache_root=store.root)
    status = read_json(store.root.parent / "runtime" / "island_logging_status.json")
    assert status["state"] == "completed" and status["done"] == 1 and status["token"] == preview["token"]
    assert set(status["records"]) == {"A", "B"}
    assert job.visit.call_count == 2 and not lease.held and driver.map_open_count >= 3
    assert not (store.root.parent / "runtime" / "minimap_nav_target.json").exists()
    assert not (store.root.parent / "runtime" / "island_route.json").exists()


def test_patrol_needs_its_own_saved_selection_and_rejects_tampering(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    lease = FakeNavLease()
    driver = _desktop_driver(lease)
    job = Mock()
    assert not run_map_patrol(driver, "logging", job, cache_root=store.root)
    original = save(store, selection)
    write_json(store.root.parent / "runtime" / "island_logging.json",
               {"selection": {**selection, "species": "fruit"}, "token": original["token"]})
    assert not run_map_patrol(driver, "logging", job, cache_root=store.root)
    assert not job.visit.called and not lease.camera_log and not lease.tapped_keys and not lease.held


def test_patrol_rejects_wrong_resolution_before_work(tmp_path: Path, monkeypatch) -> None:
    store, selection = island(tmp_path)
    save(store, selection)
    lease, job = FakeNavLease(), Mock()
    monkeypatch.setattr(lease, "capture_frame", Mock(side_effect=MapFrameRejected("1680×1050")))
    with pytest.raises(MapFrameRejected):
        run_map_patrol(_desktop_driver(lease), "logging", job, cache_root=store.root)
    job.visit.assert_not_called()
    job.release.assert_called_once()
    assert not lease.held and not lease.tapped_keys and not lease.camera_log
    status = read_json(store.root.parent / "runtime" / "island_logging_status.json")
    assert (status["state"], status["reason"], status["done"]) == ("failed", "MapResolutionUnsupported", 0)


def test_patrol_stop_releases_tool_and_movement(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    save(store, selection)
    job = Mock()
    job.visit.side_effect = TaskStopped("stop")
    lease = FakeNavLease()
    with pytest.raises(TaskStopped):
        run_map_patrol(_desktop_driver(lease), "logging", job, cache_root=store.root)
    assert job.release.called and not lease.held
    status = read_json(store.root.parent / "runtime" / "island_logging_status.json")
    assert status["state"] == "stopped" and status["done"] == 0


def test_tree_requires_direction_and_reconfirmation_before_swings(monkeypatch) -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for trunk, valid in [((655, 352), True), ((755, 405), False), ((640, 491), False), (None, False)]:
        monkeypatch.setattr("maapetit.agent.next.l2.nav_perception.detect_adjacent_tree_trunk_xy", lambda _: trunk)
        assert (trunk_ahead(frame) is not None) == valid
    camera, tools = Mock(), Mock()
    tools.confirmed.side_effect = [True, False]
    visit = LoggingJob(tools, camera).visit(heading=270, auto_eat=False)
    assert visit.state == "skipped" and not tools.swing.called and not tools.collect.called
    camera.turn.assert_called_once_with(-90.0)
    camera.restore.assert_called_once()


def test_tree_only_picks_after_confirmed_swings() -> None:
    tools = Mock()
    tools.confirmed.return_value = True
    tools.collect.return_value = True
    result = LoggingJob(tools, Mock()).visit(heading=90, auto_eat=False)
    assert result.swings == 3 and result.picked and result.state == "done"


def test_new_task_is_opt_in_and_has_a_dedicated_pipeline() -> None:
    root = Path(__file__).resolve().parents[1]
    interface = json.loads((root / "interface.json").read_text(encoding="utf-8"))
    assert "tasks/IslandPatrol.json" in interface["import"]
    tasks = json.loads((root / "tasks/IslandPatrol.json").read_text(encoding="utf-8"))["task"]
    nodes = json.loads((root / "resource/pipeline/IslandPatrol.json").read_text(encoding="utf-8"))
    for task in tasks:
        assert task["default_check"] is False and task["group"] == ["experimental"]
        assert nodes[task["entry"]]["custom_action"] == "maapetit." + task["name"]



def test_unconfirmed_stations_cannot_report_a_successful_run(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    save(store, selection)
    job = Mock()
    job.visit.return_value = StationResult("skipped", "TreeNotVisible")
    lease = FakeNavLease()
    assert not run_map_patrol(_desktop_driver(lease), "logging", job, cache_root=store.root)
    status = read_json(store.root.parent / "runtime" / "island_logging_status.json")
    assert status["state"] == "failed" and status["reason"] == "NoConfirmedTrees"
    assert status["done"] == 0 and len(status["records"]) == job.visit.call_count == 3
    assert not lease.held


def test_change_during_patrol_invalidates_remaining_work_even_with_same_token(tmp_path: Path) -> None:
    store, selection = island(tmp_path)
    preview = save(store, selection)
    runtime = store.root.parent / "runtime"

    def edit_plan(**kwargs):
        write_json(runtime / "island_logging.json", {
            "selection": {**selection, "auto_eat": True}, "token": preview["token"],
        })
        return StationResult("done", swings=3)

    job = Mock()
    job.visit.side_effect = edit_plan
    lease = FakeNavLease()
    assert not run_map_patrol(_desktop_driver(lease), "logging", job, cache_root=store.root)
    status = read_json(runtime / "island_logging_status.json")
    assert status["state"] == "failed" and status["reason"] == "PatrolChanged"
    assert job.visit.call_count == status["done"] == 1
    assert not lease.held
