"""A reviewed patrol owns its station queue. Navigation owns movement and localization."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.navigation.island_cache import IslandCacheStore
from maapetit.agent.navigation.v2_contracts import Arrival, CellId, NavGoal, NavPlanError, RouteRequest, TwinFrame, bearing_deg
from maapetit.agent.next.l3.station import StationResult
from maapetit.agent.next.l4.island_route import IslandRouteMap
from maapetit.agent.next.l4.nav_planner import SessionObstacleOverlay
from maapetit.agent.next.l4.patrol.plan import check_map, compile_patrol, validate
from maapetit.agent.next.l4.patrol.sites import Site


class StationJob(Protocol):
    def visit(self, *, heading: float, auto_eat: bool) -> StationResult: ...
    def release(self) -> None: ...


def _goal(site: Site) -> NavGoal:
    if site.stand is None:
        raise NavPlanError("UnsafeEndpoint")
    return NavGoal(site.stand, tolerance_cells=0.75, key_target=True)


class PatrolRoute:
    """A separate, failure-aware receipt for each task, independent of minimap target files."""

    def __init__(
        self, store: IslandCacheStore, kind: str, job: StationJob, clock_ms: Callable[[], int],
        log: Callable[[str], None],
    ) -> None:
        self._store = store
        self._clock = clock_ms
        self._log = log
        self._job = job
        self._path = store.root.parent / "runtime" / f"island_{kind}.json"
        self._result_path: Path = self._path.with_stem(f"island_{kind}_status")
        saved = read_json(self._path)
        if not isinstance(saved, dict) or not isinstance(saved.get("selection"), dict) or not saved.get("token"):
            raise NavPlanError("PatrolMissing")
        self._selection = saved["selection"]
        self._token = saved["token"]
        validate(self._selection, kind)
        self.island_id = self._selection["island_id"]
        self._pending: list[Site] = []
        self._last: Site | None = None
        self._island: IslandRouteMap | None = None
        self._records: dict[str, Any] = {}
        self._started = self._clock()
        self._heading: float | None = None
        self.completed = 0

    def bind(self, island: IslandRouteMap, overlay: SessionObstacleOverlay) -> tuple[NavGoal, ...]:
        if not island.grid.metadata.supports_map_ui:
            raise NavPlanError("ScanRequired")
        self.checkpoint()
        plan = compile_patrol(self._store, island, overlay.snapshot(), self._selection)
        self._pending = list(plan.reviewed(self._token))
        self._island = island
        self.report("locating")
        return (self.target(),)

    def start(self, origin: CellId) -> None:
        self.report("running")

    def target(self) -> NavGoal:
        site = self._pending[0] if self._pending else self._last
        if site is None:
            raise NavPlanError("PatrolMissing")
        return _goal(site)

    def checkpoint(self) -> bool:
        check_map(self._store, self._selection)
        current = read_json(self._path)
        if (not isinstance(current, dict) or current.get("token") != self._token
                or current.get("selection") != self._selection):
            raise NavPlanError("PatrolChanged")
        return False

    def request(self, frame: TwinFrame) -> RouteRequest:
        self.checkpoint()
        if self._island is None or not self._pending:
            raise NavPlanError("PatrolMissing")
        return self._island.request(frame, (self.target(),))

    def arrived(self, arrival: Arrival) -> None:
        self._heading = None
        island, fix, pose = self._island, arrival.fix, arrival.pose
        if (island is None or fix is None or not 0.5 <= fix.score <= 1 or arrival.goal != self.target()
                or not arrival.safe_dry_standing or not pose.position_valid or not pose.north_trusted
                or not pose.pitch_locked or not arrival.error_cells <= arrival.goal.tolerance_cells):
            return
        # A prediction (or the last anchor from an earlier segment) is not
        # evidence that a tool can be operated at this stand.
        if ((fix.point.col, fix.point.row, fix.layer) != (pose.state.col, pose.state.row, pose.state.layer)
                or fix.layer != arrival.goal.cell.layer):
            return
        spec = island.grid.metadata.spec
        current = spec.clamp_cell(fix.point.col, fix.point.row, fix.layer)
        if current != arrival.goal.cell or not island.grid.cells[current].safe_anchor:
            return
        x, y = spec.cell_to_px(fix.point.col, fix.point.row)
        site = self._pending[0]
        self._heading = bearing_deg(x, y, site.x, site.y)

    @property
    def skipped(self) -> int:
        return len(self._records) - self.completed

    def finish_leg(self, failure: str | None) -> bool:
        """Consume exactly one station. An unverified arrival never operates a tool."""
        self.checkpoint()
        site = self._pending[0]
        if failure in ("NoPath", "UnsafeEndpoint", "ArrivalUnconfirmed"):
            self._record(site, StationResult("unreachable", reason=failure), 0)
        elif failure is not None:
            raise NavPlanError(failure)
        elif self._heading is None:
            self._record(site, StationResult("unreachable", reason="ArrivalUnconfirmed"), 0)
        else:
            self.report("working")
            started = self._clock()
            try:
                result = self._job.visit(heading=self._heading, auto_eat=self._selection["auto_eat"])
            finally:
                self._job.release()
            self._record(site, result, self._clock() - started)
            if result.state == "failed":
                raise NavPlanError(result.reason or "StationFailed")
        self._last = self._pending.pop(0)
        self._heading = None
        self.report("running")
        return bool(self._pending)

    def _record(self, site: Site, result: StationResult, duration_ms: int) -> None:
        self._records[site.id] = {**result.receipt(), "elapsedMs": max(0, duration_ms)}
        self.completed += int(result.state == "done")
        self._log(f"[{self._selection['kind']}] {site.id} {result.state} {result.reason} · {self.completed} 完成")

    def finish(self, state: str, reason: str = "") -> None:
        if state == "failed" and self._pending and self._pending[0].id not in self._records:
            self._record(self._pending[0], StationResult("failed", reason=reason), 0)
        self.report(state, reason)

    def report(self, state: str, reason: str = "") -> None:
        write_json(self._result_path, {
            "token": self._token, "island_id": self.island_id, "map_revision": self._selection["map_revision"],
            "state": state, "reason": reason, "done": self.completed, "records": self._records,
            "current": self._pending[0].id if self._pending and state in ("running", "working") else None,
            "elapsedMs": max(0, self._clock() - self._started),
        })
