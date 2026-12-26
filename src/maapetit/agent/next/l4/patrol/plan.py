"""Compile a map selection into a reviewed, finite patrol. No controller is loaded here."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

from maapetit.agent.navigation.island_cache import IslandCacheStore, map_revision
from maapetit.agent.navigation.v2_contracts import CellId, GridPoint, NavPlanError, ObstacleView
from maapetit.agent.next.l4.island_route import IslandRouteMap
from maapetit.agent.next.l4.nav_planner import SessionObstacleOverlay, TimeCostSearch, reachable_cells
from maapetit.agent.next.l4.patrol.sites import PatrolGround, Site, tree_sites


def check_map(store: IslandCacheStore, selection: dict[str, Any]) -> None:
    cid = selection["island_id"]
    if (map_revision(store.load_meta(cid) or {}) != selection["map_revision"]
            or store.load_overrides(cid)["revision"] != selection["overrides_revision"]):
        raise NavPlanError("MapChanged")


def validate(selection: dict[str, Any], kind: str) -> None:
    limit = selection.get("limit")
    excluded = selection.get("excluded")
    if (selection.get("kind") != kind or not isinstance(selection.get("island_id"), str)
            or not selection.get("map_revision") or type(selection.get("overrides_revision")) is not int
            or type(limit) is not int or not 0 <= limit <= 1000
            or not isinstance(excluded, list) or len(excluded) > 1000
            or not all(isinstance(uid, str) and 0 < len(uid) <= 96 for uid in excluded)
            or type(selection.get("auto_eat")) is not bool):
        raise NavPlanError("InvalidRoute")
    if kind == "logging":
        if selection.get("species") not in ("plain", "fruit", "all"):
            raise NavPlanError("InvalidRoute")
    else:
        raise NavPlanError("InvalidRoute")


def _origin(island: IslandRouteMap, closed: frozenset[CellId], selection: dict[str, Any]) -> CellId:
    start = selection.get("start")
    if start is not None:
        return island.resolve(start, closed)
    spec = island.grid.metadata.spec
    pt = GridPoint(spec.width / 2, spec.height / 2)
    cell = island.grid.nearest_walkable(pt, max_radius=max(spec.width, spec.height), blocked=closed)
    if cell is None:
        raise NavPlanError("UnsupportedStart")
    return cell


@dataclass(frozen=True)
class PatrolPlan:
    visits: tuple[Site, ...]
    preview: dict[str, Any]

    def reviewed(self, token: str) -> tuple[Site, ...]:
        if not token or token != self.preview["token"] or not self.visits:
            raise NavPlanError("PatrolChanged")
        return self.visits


def compile_patrol(
    store: IslandCacheStore, island: IslandRouteMap, obstacles: ObstacleView, selection: dict[str, Any],
) -> PatrolPlan:
    validate(selection, selection["kind"])
    island.check(selection)
    start = _origin(island, obstacles.blocked | island.policy.forbidden, selection)
    reachable = reachable_cells(island.grid, obstacles, island.policy, start)
    ground = PatrolGround(island, obstacles.blocked, reachable)
    sites = tree_sites(store, ground, selection)
    if len(sites) > 4000:
        raise NavPlanError("NarrowArea")
    cursor = start
    markers = {s.id: s.marker(island) for s in sites}
    pending = {s.id: s for s in sites if s.stand and not s.excluded}
    limit = selection["limit"] or len(pending)
    search = TimeCostSearch(island.profile)
    visits: list[Site] = []
    path = [island.point(cursor)]
    meters = 0.0
    # Visit the nearest remaining stand, checking reachability against the same V2
    # overlay as live movement. A disconnected island cannot consume the visit limit.
    while pending and len(visits) < limit:
        def cost(site: Site) -> float:
            stand = site.stand
            return (math.hypot(stand.col - cursor.col, stand.row - cursor.row)
                    + abs(stand.layer - cursor.layer) * 2) if stand else math.inf
        next_site = min(pending.values(), key=cost)
        del pending[next_site.id]
        stand = next_site.stand
        assert stand is not None
        try:
            edges, _ = search.search(island.grid, obstacles, island.policy, cursor, stand)
        except NavPlanError as exc:
            if exc.code not in ("NoPath", "UnsafeEndpoint"):
                raise
            markers[next_site.id]["state"] = "unreachable"
            continue
        previous = None
        for edge in edges:
            delta = (edge.dst.col - edge.src.col, edge.dst.row - edge.src.row)
            if previous and previous != delta:
                path.append(island.point(edge.src))
            previous = delta
            meters += edge.length_m
        cursor = stand
        path.append(island.point(cursor))
        visits.append(next_site)
        markers[next_site.id]["order"] = len(visits)
    for uid in pending:
        markers[uid]["state"] = "deferred"
    check_map(store, selection)
    encoded = json.dumps([selection, list(markers.values())], sort_keys=True, allow_nan=False, separators=(",", ":"))
    return PatrolPlan(tuple(visits), {
        "token": hashlib.sha256(encoded.encode()).hexdigest(),
        "sites": list(markers.values()),
        "meters": round(meters, 1), "path": path, "start": island.point(start),
    })


def preview_patrol(store: IslandCacheStore, selection: dict[str, Any]) -> dict[str, Any]:
    validate(selection, selection["kind"])
    island = IslandRouteMap.load(store, selection["island_id"])
    persistence = store.root.parent / "navigation" / "learned_obstacles.json"
    obstacles = SessionObstacleOverlay(island.grid, persistence_path=persistence).snapshot()
    return compile_patrol(store, island, obstacles, selection).preview


def main() -> None:
    try:
        selection = json.loads(sys.stdin.buffer.read(65537))
        result = preview_patrol(IslandCacheStore(Path(sys.argv[1])), selection)
    except NavPlanError as exc:
        result = {"error": exc.code}
    except (KeyError, OSError, TypeError, ValueError, AttributeError, OverflowError):
        result = {"error": "InvalidRoute"}
    sys.stdout.buffer.write(json.dumps(result, allow_nan=False, ensure_ascii=False).encode())


if __name__ == "__main__":
    main()
