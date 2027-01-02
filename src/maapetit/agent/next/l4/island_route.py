"""Map admission, route resolution and in-flight edits shared by the desktop and the agent."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import time
from typing import Any

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.scan_identity import live_map
from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.v2_contracts import (
    Arrival, CellId, GridPoint, KeyMask, MotionPhase, NavGoal, NavGridSnapshot, NavPlanError,
    ObstacleView, RoutePlan, RoutePolicy, RouteRequest, SegmentKind, TravelMode, TwinFrame, TwinState, build_nav_grid_from_weighted,
)
from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid
from maapetit.agent.navigation.motion_model import MotionProfile
from maapetit.agent.navigation.start_clearance import preview_can_face
from maapetit.agent.next.l4.nav_planner import RoutePreRehearsalPlanner, SessionObstacleOverlay

MAX_GOALS = 64


def _forbidden(grid: NavGridSnapshot, blocks: list[list[float]]) -> frozenset[CellId]:
    if not blocks:
        return frozenset()
    if len(blocks) > 256:
        raise NavPlanError("InvalidRoute")
    size = grid.metadata.spec.resolution_px
    # Exclude every intersecting cell, including the edges of a hand-drawn region.
    return frozenset(c for c in grid.cells if any(
        c.col * size < x + w and (c.col + 1) * size > x
        and c.row * size < y + h and (c.row + 1) * size > y
        for x, y, w, h in blocks
    ))


def _checked_point(point: Any, width: int, height: int) -> tuple[float, float]:
    if isinstance(point, dict):
        x, y = point.get("x"), point.get("y")
        if type(x) in (float, int) and type(y) in (float, int) and 0 <= x < width and 0 <= y < height:
            return float(x), float(y)
    raise NavPlanError("InvalidPoint")


@dataclass(frozen=True)
class IslandRouteMap:
    grid: NavGridSnapshot
    terrain: WeightedTraversableGrid
    metadata: dict[str, Any]
    calibration: dict[str, Any]
    profile: MotionProfile
    policy: RoutePolicy
    edits: int

    @classmethod
    def load(cls, store: IslandCacheStore, cid: str, *, anchor_meters: float = 6.0,
             travel_mode: str = "walk") -> IslandRouteMap:
        meta = store.load_meta(cid) or {}
        revision = map_revision(meta)
        if not revision:
            raise NavPlanError("map_updating" if meta.get("updating") else "incomplete_cache")
        if meta.get("map_source") == "visual":
            raise NavPlanError("VisualOnly")
        terrain = store.load_grid(cid)
        if terrain is None:
            raise NavPlanError("incomplete_cache")
        if map_revision(store.load_meta(cid) or {}) != revision:
            raise NavPlanError("MapChanged")
        world = WorldGrid.from_meta(meta.get("world_grid"))
        cell = 0.6
        if terrain.terrain is not None and math.isfinite(float(terrain.terrain.cell_meters)) and terrain.terrain.cell_meters > 0:
            cell = float(terrain.terrain.cell_meters)
        elif world is not None and terrain.shape[1] > 0:
            cell = world.meters_per_cell * world.width / terrain.shape[1]
        grid = build_nav_grid_from_weighted(
            terrain, map_id=cid, map_revision=revision, planet_name=str(meta.get("planet_name") or cid),
            meters_per_cell=cell, supports_rescue=True,
            supports_map_ui=live_map(meta) and (store.island_dir(cid) / "pano_rect.png").is_file(),
        )
        cal = store.load_calibration(cid)
        dpp = float(cal.get("deg_per_mouse_px") or 0.053618)
        profile = MotionProfile(
            profile_id=f"16x9-{cid[:12]}", deg_per_mouse_px=dpp if 0.02 <= dpp <= 0.45 else 0.053618,
            anchor_meters=max(5.0, anchor_meters),
        )
        edits = store.load_overrides(cid)
        policy = RoutePolicy(
            travel_mode=TravelMode.SLOW if travel_mode.lower() == "slow" else TravelMode.WALK,
            forbidden=_forbidden(grid, edits.get("nav_blocks", [])),
        )
        result = cls(grid, terrain, meta, cal, profile, policy, int(edits["revision"]))
        result.ensure_current(store)
        return result

    def ensure_current(self, store: IslandCacheStore) -> None:
        identity = self.grid.metadata
        try:
            current = store.revisions(identity.map_id)
        except (OSError, ValueError, TypeError) as exc:
            raise NavPlanError("MapChanged") from exc
        if current != (identity.map_revision, self.edits):
            raise NavPlanError("MapChanged")

    def check(self, command: dict[str, Any]) -> None:
        if type(command.get("prefer_stairs", True)) is not bool:
            raise NavPlanError("InvalidRoute")
        identity = self.grid.metadata
        if (command.get("island_id") != identity.map_id or command.get("map_revision") != identity.map_revision
                or command.get("overrides_revision") != self.edits):
            raise NavPlanError("MapChanged")

    def resolve(self, point: Any, blocked: frozenset[CellId], *, exact: bool = False) -> CellId:
        spec = self.grid.metadata.spec
        x, y = _checked_point(point, self.terrain.pano_w, self.terrain.pano_h)
        # Pixel selections use half-open cells, like the canvas. Rounding the
        # fractional grid coordinate would send exact borders to even cells.
        at = GridPoint(math.floor(x / spec.resolution_px), math.floor(y / spec.resolution_px))
        cell = self.grid.nearest_walkable(at, max_radius=12, blocked=blocked | self.policy.forbidden)
        if cell is None:
            raise NavPlanError("goal_unreachable")
        if exact and (cell.col != round(at.col) or cell.row != round(at.row)):
            raise NavPlanError("LandingChanged")
        return cell

    def point(self, cell: CellId) -> dict[str, float]:
        x, y = self.grid.metadata.spec.cell_to_px(cell.col, cell.row)
        return {"x": min(x, self.terrain.pano_w - 0.01), "y": min(y, self.terrain.pano_h - 0.01)}

    def goals(self, command: dict[str, Any], blocked: frozenset[CellId], *, exact: bool) -> tuple[NavGoal, ...]:
        self.check(command)
        points = command.get("goals")
        if not isinstance(points, list) or not 1 <= len(points) <= MAX_GOALS:
            raise NavPlanError("InvalidRoute")
        return tuple(NavGoal(cell=self.resolve(p, blocked, exact=exact), tolerance_cells=0.85, key_target=True)
                     for p in points)

    def request(self, start: TwinFrame, goals: tuple[NavGoal, ...],
                command: dict[str, Any] | None = None) -> RouteRequest:
        policy = self.policy
        if command is not None and command.get("prefer_stairs") is False:
            policy = replace(policy, prefer_stairs=False)
        return RouteRequest(start=start, goals=goals, policy=policy, profile_id=self.profile.profile_id)

    def frame(self, cell: CellId, now_ms: int = 0) -> TwinFrame:
        node = self.grid.get(cell)
        height = (node.elevation_m if node is not None else None) or 0.0
        state = TwinState(float(cell.col), float(cell.row), cell.layer, height, 0.0, 0.0, 0.0, KeyMask.NONE, 0.0, 0.0)
        return TwinFrame(seq=0, mono_ms=now_ms, state=state, phase=MotionPhase.IDLE)


def plan_summary(plan: RoutePlan) -> dict[str, Any]:
    return {
        "map": f"{plan.map_id}@{plan.map_revision}", "overlayVersion": plan.overlay_version,
        "origin": [plan.trajectory[0].pose.col, plan.trajectory[0].pose.row] if plan.trajectory else None,
        "profileId": plan.profile_id, "totalSeconds": round(plan.total_seconds, 2),
        "costSeconds": round(plan.cost_seconds, 2), "goalEnds": list(plan.goal_end_indices),
        "segments": [
            {"index": idx, "kind": s.kind.value, "keys": str(s.keys), "passage": s.passage.value,
             "preTurnMs": round(s.pre_turn_ms, 1), "holdMs": round(s.hold_ms, 1),
             "lengthM": round(s.length_m, 2), "endCol": round(s.expected_end.col, 2),
             "endRow": round(s.expected_end.row, 2), "endLayer": s.expected_end.layer}
            for idx, s in enumerate(plan.segments)
        ],
    }


def itinerary(goals: tuple[NavGoal, ...], command: dict[str, Any], start: CellId) -> tuple[NavGoal, ...]:
    passes = command.get("passes", 1)
    if type(passes) is not int or not 1 <= passes <= 20 or len(goals) * passes > 256:
        raise NavPlanError("InvalidRoute")
    if command.get("return_to_start") is True:
        goals += (NavGoal(cell=start, tolerance_cells=0.85, key_target=True),)
    return goals * passes


def preview_route(
    store: IslandCacheStore, command: dict[str, Any], *, review: bool = False,
) -> dict[str, Any]:
    """Offline entry point. No controller, capture, input lease, or running minimap state."""
    island = IslandRouteMap.load(store, str(command.get("island_id") or ""))
    overlays = store.root.parent / "navigation" / "learned_obstacles.json"
    obstacles = SessionObstacleOverlay(island.grid, persistence_path=overlays).snapshot()
    goals = island.goals(command, obstacles.blocked, exact=False)
    result: dict[str, Any] = {"goals": [island.point(g.cell) for g in goals]}
    try:
        if command.get("start") is not None:
            result.update(_preview_path(store, command, island, obstacles, goals))
    except NavPlanError as exc:
        # Saving one valid landing does not imply the selected origin can reach
        # it. A stale request or invalid destination is never a partial success.
        if not review or len(goals) != 1 or exc.code not in (
            "UnsupportedStart", "NoPath", "goal_unreachable", "ArrivalUnconfirmed",
        ):
            raise
        result["routeError"] = exc.code
    island.ensure_current(store)
    return result


def _preview_path(
    store: IslandCacheStore, command: dict[str, Any], island: IslandRouteMap,
    obstacles: ObstacleView, goals: tuple[NavGoal, ...],
) -> dict[str, Any]:
    start = island.resolve(command["start"], obstacles.blocked)
    plan = RoutePreRehearsalPlanner(island.profile).rehearse(
        island.grid, obstacles, island.request(island.frame(start), itinerary(goals, command, start), command),
    )
    spec = island.grid.metadata.spec
    path = [{**island.point(start), "jump": False}]
    for segment in plan.segments:
        if not segment.edges:
            continue
        end = segment.expected_end
        x, y = spec.cell_to_px(end.col, end.row)
        path.append({"x": x, "y": y, "jump": segment.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP)})
    log = read_json(store.root.parent / "runtime" / "route-history.json", [])
    times = []
    for entry in log if isinstance(log, list) else []:
        if not isinstance(entry, dict) or entry.get("map") != island.grid.metadata.map_revision:
            continue
        observations = entry.get("observations")
        for item in observations if isinstance(observations, list) else []:
            if not isinstance(item, dict) or item.get("reason") != "min_to_max":
                continue
            elapsed = item.get("elapsedMs")
            if isinstance(elapsed, dict) and elapsed and all(type(t) is int and 0 <= t <= 49000 for t in elapsed.values()):
                times.append(sum(elapsed.values()) / 1000)
    count = len(plan.anchors)
    safe_start = preview_can_face(
        island.grid, start, obstacles.blocked | island.policy.forbidden, blocked_steps=obstacles.blocked_steps,
    )
    return dict(
        **({} if safe_start else {"startWarning": "UnsafeEndpoint"}),
        checks=count, checkSeconds=round(count * (sum(times)/len(times) if times else 12.5), 1),
        start=island.point(start), path=path, seconds=round(plan.total_seconds, 1),
        meters=round(sum(seg.length_m for seg in plan.segments), 1),
        jumps=sum(1 for p in path if p["jump"]), count=len(plan.goal_end_indices),
    )


class LiveRoute:
    """One agent owns movement. Only a newer command for this session may edit its remaining legs."""

    def __init__(self, store: IslandCacheStore, session_id: str) -> None:
        self._store = store
        self.runtime = store.root.parent / "runtime"
        self.session_id = session_id
        self._command = self._read()
        self._latest_seen = self._command
        self.observations: list[dict[str, Any]] = []
        if self._command.get("action") not in ("start", "locate") or self._command["seq"] != 1:
            raise NavPlanError("StaleRequest")
        prior = read_json(self.runtime / "island_route_status.json")
        if isinstance(prior, dict) and prior.get("session_id") == session_id and prior.get("claimed"):
            raise NavPlanError("StaleRequest")
        self.island_id = str(self._command.get("island_id", ""))
        if not self.island_id or not self._command.get("map_revision"):
            raise NavPlanError("InvalidRoute")
        self._claimed = False
        self.completed = 0
        self._skipped = 0
        self._remaining: tuple[NavGoal, ...] = ()
        self._island: IslandRouteMap | None = None
        self._overlay: SessionObstacleOverlay | None = None
        self._origin: CellId | None = None

    def _read(self) -> dict[str, Any]:
        data = read_json(self.runtime / "island_route.json")
        if (not self.session_id or not isinstance(data, dict) or data.get("session_id") != self.session_id
                or type(data.get("seq")) is not int):
            raise NavPlanError("StaleRequest")
        return data

    @property
    def locate_only(self) -> bool:
        return str(self._command["action"]) == "locate"

    def search_hint(self, island: IslandRouteMap) -> tuple[float, float] | None:
        """Only a map-scoped first command may guide the initial visual search."""
        point = self._command.get("search_hint")
        if point is None:
            return None
        island.check(self._command)
        if self._command.get("start") is not None or self._command.get("action") not in ("start", "locate"):
            raise NavPlanError("InvalidRoute")
        return _checked_point(point, island.terrain.pano_w, island.terrain.pano_h)

    def ensure_owner(self, island: IslandRouteMap) -> None:
        current = self._read()
        island.check(current)
        # A sequence identifies one immutable request, including while it is queued.
        if current["seq"] == self._latest_seen["seq"]:
            if current != self._latest_seen:
                raise NavPlanError("StaleRequest")
            return
        if (self.locate_only or current["seq"] != self._command["seq"] + 1
                or current.get("action") not in ("skip", "replace")):
            raise NavPlanError("StaleRequest")
        self._latest_seen = current

    def claim_location(self) -> IslandRouteMap:
        island = IslandRouteMap.load(self._store, self.island_id)
        island.check(self._command)
        if not self.locate_only or not island.grid.metadata.supports_map_ui:
            raise NavPlanError("ScanRequired")
        self._claimed = True
        self.report("locating")
        return island

    def located(self, point: GridPoint, island: IslandRouteMap) -> None:
        if self._read() != self._command:
            raise NavPlanError("StaleRequest")
        island.ensure_current(self._store)
        x, y = island.grid.metadata.spec.cell_to_px(point.col, point.row)
        _checked_point({"x": x, "y": y}, island.terrain.pano_w, island.terrain.pano_h)
        self.report("located", player={"x": x, "y": y})

    def report(self, state: str, reason: str = "", *, player: dict[str, float] | None = None) -> None:
        status = {
            "session_id": self.session_id, "seq": self._command["seq"],
            "island_id": self.island_id, "map_revision": self._command["map_revision"],
            "overrides_revision": self._command.get("overrides_revision"), "player": player,
            "prefer_stairs": self._command.get("prefer_stairs", True),
            "state": state, "reason": reason, "claimed": self._claimed, "done": self.completed, "skipped": self._skipped,
            "remaining": len(self._remaining),
            "observed_at_ms": time.time_ns() // 1_000_000 if player else None,
            "pending_goals": [self._island.point(g.cell) for g in self._remaining] if self._island else [],
        }
        current = read_json(self.runtime / "island_route.json")
        if not isinstance(current, dict) or current.get("session_id") != self.session_id:
            return
        if current.get("seq") != self._command["seq"] and state not in ("stopped", "failed"):
            return
        write_json(self.runtime / "island_route_status.json", status)
        if state in ("located", "failed", "completed", "stopped", "arrived", "locating"):
            journal = self.runtime / "route-history.json"
            try:
                entries = read_json(journal, [])
                record = dict(session=self.session_id, seq=self._command["seq"], time=time.time_ns() // 1_000_000,
                              action=self._command["action"], state=state, reason=reason,
                              map=self._command["map_revision"], player=player,
                              observations=self.observations, goals=(self._command.get("goals") or [])[:16])
                write_json(journal, [record, *(entries[:31] if isinstance(entries, list) else [])])
            except OSError:
                pass

    def bind(self, island: IslandRouteMap, overlay: SessionObstacleOverlay) -> tuple[NavGoal, ...]:
        if not island.grid.metadata.supports_map_ui:
            raise NavPlanError("ScanRequired")
        if self.locate_only:
            raise NavPlanError("StaleRequest")
        self._island, self._overlay = island, overlay
        self._remaining = island.goals(self._command, overlay.snapshot().blocked, exact=True)
        itinerary(self._remaining, self._command, self._remaining[0].cell)
        self._claimed = True
        self.report("locating")
        return self._remaining

    def start(self, origin: CellId) -> None:
        self._origin = origin
        self._remaining = itinerary(self._remaining, self._command, origin)
        self.report("running")

    def request(self, frame: TwinFrame) -> RouteRequest:
        if self._island is None or not self._remaining:
            raise NavPlanError("StaleRequest")
        return self._island.request(frame, self._remaining, self._command)

    def target(self) -> NavGoal:
        return self._remaining[0] if self._remaining else self._last_arrival

    def arrived(self, arrival: Arrival) -> None:
        if not self._remaining or self._remaining[0] != arrival.goal:
            raise NavPlanError("StaleRequest")
        self._last_arrival = arrival.goal
        self.completed += 1
        self._remaining = self._remaining[1:]
        self.report("running")

    def checkpoint(self) -> bool:
        island, overlay = self._island, self._overlay
        if island is None or overlay is None or self._origin is None:
            raise NavPlanError("StaleRequest")
        island.ensure_current(self._store)
        self.ensure_owner(island)
        latest = self._latest_seen
        if latest["seq"] == self._command["seq"]:
            return False
        if latest.get("cursor") != self.completed + self._skipped:
            # An arrival raced a UI command. Acknowledge the stale edit without
            # skipping the next unreviewed point or replaying a completed leg.
            self._command = {**self._command, "seq": latest["seq"]}
            self.report("running", "WaypointChanged")
            return False
        if latest.get("action") == "skip":
            if len(self._remaining) < 2:
                raise NavPlanError("WaypointChanged")
            self._skipped += 1
            self._remaining = self._remaining[1:]
        elif latest.get("action") == "replace":
            goals = island.goals(latest, overlay.snapshot().blocked, exact=True)
            self._remaining = itinerary(goals, latest, self._origin)
        else:
            raise NavPlanError("StaleRequest")
        self._command = latest
        self.report("running")
        return True


def main() -> None:
    """Portable offline planner protocol. Read one UTF-8 request, return one UTF-8 result."""
    import json
    from pathlib import Path
    import sys

    try:
        command = json.loads(sys.stdin.buffer.read(65537))
        store = IslandCacheStore(Path(sys.argv[1]))
        result = preview_route(store, command, review=True)
    except NavPlanError as exc:
        result = {"error": exc.code}
    except (KeyError, OSError, TypeError, ValueError):
        result = {"error": "InvalidRoute"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8"))


if __name__ == "__main__":
    main()
