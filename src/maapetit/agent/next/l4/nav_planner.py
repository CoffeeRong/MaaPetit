"""L4 Navigation V2 规划与策略内核：AnchorPolicy、SessionObstacleOverlay、TimeCostSearch、SegmentCompiler 与 RecoveryPolicy。

严格遵循 ``agent/next/`` 分层约束：本模块属于 L4，仅导入 L3 (``nav_twin``) 与纯数据契约，不接触 ``Runtime``。
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
import heapq
import math
from pathlib import Path
import time
from typing import Any

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.navigation.v2_contracts import (
    CellId,
    CollisionAssessment,
    CollisionState,
    FixReason,
    GridPoint,
    KeyMask,
    NavEdge,
    NavGoal,
    NavGridSnapshot,
    NavPlanError,
    ObstacleView,
    Passage,
    PlannedFix,
    PositionFix,
    RecoveryAction,
    RecoveryDecision,
    Region,
    RoutePlan,
    RoutePolicy,
    RouteRequest,
    RouteSegment,
    SegmentKind,
    Suppression,
    Surface,
    TracePoint,
    TravelMode,
    TwinState,
    bearing_deg,
    cell_distance,
    wrap_180,
)
from maapetit.agent.navigation.motion_model import MotionModel, MotionProfile


@dataclass(frozen=True, slots=True)
class AnchorPermit:
    permit_id: int
    reason: FixReason
    uses_map: bool


class AnchorPolicy:
    """单会话严格 M 图锚点门控（对齐 BPP AnchorPolicy）。

    硬不变量：转向、可逆镜头事务、单/双台阶跳跃、窄台地或未停稳时绝不签发开图许可。
    """

    def __init__(
        self,
        *,
        uses_map: bool,
        threshold_meters: float = 25.0,
        anchored: bool = False,
        initial_distance_m: float = 0.0,
        steady_heading: bool = False,
    ) -> None:
        if not math.isfinite(threshold_meters) or threshold_meters <= 0.0:
            raise ValueError("threshold_meters must be positive finite")
        if not math.isfinite(initial_distance_m) or initial_distance_m < 0.0:
            raise ValueError("initial_distance_m must be non-negative finite")
        self._threshold = float(threshold_meters)
        self._steady_heading = steady_heading
        self._uses_map = bool(uses_map)
        self.anchored = bool(anchored)
        self._distance_m: float = float(initial_distance_m)
        self.map_opens: int = 0
        self.failures: int = 0
        self._pending: FixReason | None = None
        self._active: AnchorPermit | None = None
        self._issued: int = 0
        self._opened: bool = False

    @property
    def distance_m(self) -> float:
        return self._distance_m

    @property
    def threshold_meters(self) -> float:
        return self._threshold

    @property
    def next_reason_label(self) -> str:
        if not self.anchored:
            return "Start"
        if self._pending is not None:
            return self._pending.name
        return f"LongDistance({self._distance_m:.1f}/{self._threshold:.0f}m)"

    @property
    def steady_heading(self) -> bool:
        return self._steady_heading

    def reset_motion(self) -> None:
        self._steady_heading = False

    def observe_walk(self, start: PositionFix, end: PositionFix, prediction: TwinState) -> None:
        """Only an uninterrupted, verified walk can extend the next periodic interval."""
        self._steady_heading = (
            min(start.score, end.score) >= .8 and start.layer is not None and start.layer == end.layer
            and max(start.error_cells, end.error_cells) <= .85
            and math.hypot(end.point.col - prediction.col, end.point.row - prediction.row) <= .85
        )

    def interval(self, terrain: Passage) -> float:
        # Multipliers apply to the island's own calibrated distance, not to a
        # second, independent timer. Unsafe cells accumulate debt until dry land.
        if self._steady_heading and self._threshold >= 5.0 and terrain in (Passage.OPEN, Passage.ROAD):
            factor = 3.5 if terrain is Passage.OPEN else 1.5
            return min(self._threshold * factor, max(self._threshold, 25.0))
        if terrain is Passage.OPEN:
            extended = self._threshold * (2.0 if self._threshold >= 5.0 else 1.4)
            return min(extended, max(self._threshold, 25.0))
        return self._threshold * (0.45 if terrain.cautious else 1.0)

    def queue_layer_change(self) -> None:
        self._queue(FixReason.RECOVERY)

    def evaluate(
        self,
        traveled_m: float,
        *,
        safe_stop: bool,
        suppressed: Suppression = Suppression.NONE,
        key_target: CellId | None = None,
        confirmed_fault: bool = False,
        passage: Passage = Passage.ROAD,
        north_and_pitch_ready: bool = True,
    ) -> AnchorPermit | None:
        if traveled_m < 0.0 or not math.isfinite(traveled_m):
            raise ValueError("traveled_m must be non-negative finite")
        if self._active is not None:
            raise RuntimeError("Anchor permit already outstanding")
        self._distance_m += float(traveled_m)
        if self._distance_m >= self.interval(passage):
            self._queue(FixReason.LONG_DISTANCE)
        if key_target is not None:
            self._queue(FixReason.KEY_TARGET)
        if confirmed_fault:
            self._queue(FixReason.RECOVERY)
        if not safe_stop or not north_and_pitch_ready or suppressed != Suppression.NONE:
            return None
        if self.anchored and self._pending is None:
            return None
        self._opened = False
        self._issued += 1
        reason = self._pending if self.anchored and self._pending is not None else FixReason.START
        self._active = AnchorPermit(self._issued, reason, self._uses_map)
        return self._active

    def map_opened(self, permit: AnchorPermit) -> None:
        self._check(permit)
        if not self._uses_map or self._opened:
            raise RuntimeError("Map open not authorized for this permit")
        self._opened = True
        self.map_opens += 1

    def complete(self, permit: AnchorPermit, *, accepted: bool) -> None:
        self._check(permit)
        if accepted and self._uses_map and not self._opened:
            raise RuntimeError("A map observation must consume its open permit")
        self._active = None
        if not accepted:
            self.failures += 1
            return
        self._distance_m = 0.0
        self.anchored = True
        self._pending = None

    def _check(self, permit: AnchorPermit) -> None:
        if permit is None or permit is not self._active:
            raise RuntimeError("Expired or foreign anchor permit")

    def _queue(self, reason: FixReason) -> None:
        if self._pending is None or reason.value > self._pending.value:
            self._pending = reason


class SessionObstacleOverlay:
    """会话级动态障碍与跨会话学习障碍叠加层（软障碍 → 连续确认升级硬障碍）。"""

    def __init__(
        self,
        grid: NavGridSnapshot,
        *,
        persistence_path: Path | str | None = None,
        confirmation_count: int = 2,
        soft_penalty_s: float = 4.5,
        clock: Callable[[], float] = time.time,
        lifetime_s: float = 24 * 3600,
    ) -> None:
        self.grid = grid
        self.persistence_path = Path(persistence_path) if persistence_path is not None else None
        self.confirmation_count = max(2, int(confirmation_count))
        self._now = clock
        self._lifetime = max(1.0, float(lifetime_s))
        self._expiry: dict[CellId, float] = {}
        self.soft_penalty_s = max(0.5, float(soft_penalty_s))
        self._version: int = 1
        self._blocked: set[CellId] = set()
        self._detours: dict[CellId, float] = {}
        self._soft_lifetime = min(self._lifetime, 45.)
        self._contacts: dict[CellId, tuple[float, set[object]]] = {}
        self._blocked_steps: dict[tuple[CellId, CellId], float | None] = {}
        self._load_persisted()

    @property
    def version(self) -> int:
        return self._version

    def _expire(self) -> float:
        now = self._now()
        for cell, until in list(self._expiry.items()):
            if not now < until <= now + self._lifetime:
                del self._expiry[cell]
                self._blocked.discard(cell)
                self._version += 1
        for cell, (until, _) in list(self._contacts.items()):
            if not now < until <= now + self._soft_lifetime:
                del self._contacts[cell]
                self._version += 1
        for cell, until in list(self._detours.items()):
            if not now < until <= now + self._soft_lifetime:
                del self._detours[cell]
                self._version += 1
        for pair, until in list(self._blocked_steps.items()):
            if until is not None and not now < until <= now + self._soft_lifetime:
                del self._blocked_steps[pair]
                self._version += 1
        return now

    def snapshot(self) -> ObstacleView:
        self._expire()
        risk = dict.fromkeys(self._detours, self.soft_penalty_s)
        risk.update({cell: len(hits) * self.soft_penalty_s for cell, (_, hits) in self._contacts.items()})
        return ObstacleView(self._version, frozenset(self._blocked), risk, frozenset(self._blocked_steps))

    def avoid_temporarily(self, cell: CellId) -> None:
        now = self._expire()
        if self.grid.has_walkable(cell) and cell not in self._blocked:
            self._detours[cell] = now + self._soft_lifetime
            self._version += 1

    def report_contact(
        self, cell: CellId, *, confirmed: bool = True, evidence_id: str | None = None,
    ) -> ObstacleView:
        """Only distinct verified actions within one time window can teach a hard block."""
        if not confirmed:
            self.avoid_temporarily(cell)
            return self.snapshot()
        now = self._expire()
        if not self.grid.has_walkable(cell) or cell in self._blocked:
            return self.snapshot()
        # Weak detours and duplicate frames cannot extend the first hit's life.
        _, hits = self._contacts.setdefault(cell, (now + self._soft_lifetime, set()))
        evidence = evidence_id if evidence_id is not None else object()
        if evidence not in hits:
            hits.add(evidence)
            self._version += 1
            if len(hits) >= self.confirmation_count:
                self._expiry[cell] = now + self._lifetime
                self._blocked.add(cell)
                self._contacts.pop(cell)
                self._detours.pop(cell, None)
                self._save_persisted()
        return self.snapshot()

    def crossed(self, cells: tuple[CellId, ...]) -> None:
        for cell in cells:
            if cell in self._contacts or cell in self._detours:
                self._contacts.pop(cell, None)
                self._detours.pop(cell, None)
                self._version += 1

    def block_hard(self, cell: CellId) -> ObstacleView:
        """A forced block has no visual confirmation. Keep it local to this run."""
        self._expire()
        if cell not in self._blocked:
            self._blocked.add(cell)
            self._contacts.pop(cell, None)
            self._detours.pop(cell, None)
            self._version += 1
        return self.snapshot()

    def block_step(self, edge: NavEdge) -> ObstacleView:
        now = self._expire()
        pair = (edge.src, edge.dst)
        if pair not in self._blocked_steps:
            temporary = edge.kind in (SegmentKind.AXIS, SegmentKind.DIAGONAL45)
            self._blocked_steps[pair] = now + self._soft_lifetime if temporary else None
            self._version += 1
        return self.snapshot()

    def _load_persisted(self) -> None:
        if self.persistence_path is None or not self.persistence_path.is_file():
            return
        raw = read_json(self.persistence_path, default=None)
        if not isinstance(raw, dict):
            return
        entry = raw.get(self.grid.metadata.map_id)
        if not isinstance(entry, dict) or entry.get("revision") != self.grid.metadata.map_revision:
            return
        entries = entry.get("confirmed")
        if not isinstance(entries, list):
            return  # legacy records lack age/evidence, never promote them indefinitely
        now = self._now()
        for item in entries:
            if not isinstance(item, list) or len(item) != 4 or not all(type(v) is int for v in item[:3]):
                continue
            x, y, layer, expires = item
            if type(expires) not in (int, float) or not now < expires <= now + self._lifetime:
                continue
            cid = CellId(x, y, layer)
            if self.grid.has_walkable(cid):
                self._expiry[cid] = expires
                self._blocked.add(cid)

    def _save_persisted(self) -> None:
        if self.persistence_path is None:
            return
        try:
            existing = read_json(self.persistence_path, default={})
            payload: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
            payload[self.grid.metadata.map_id] = {
                "revision": self.grid.metadata.map_revision,
                "confirmed": sorted([c.col, c.row, c.layer, expiry] for c, expiry in self._expiry.items()),
            }
            write_json(self.persistence_path, payload)
        except (OSError, TypeError, ValueError):
            pass


def dry_approach(grid: NavGridSnapshot, edge: NavEdge) -> bool:
    """The last measured dry cell can authorize just one axial move onto a lip."""
    a, b = edge.src, edge.dst
    return (edge.kind is SegmentKind.AXIS and a.layer == b.layer
            and abs(a.col-b.col) + abs(a.row-b.row) == 1 and grid.cells[a].safe_anchor)


@dataclass(frozen=True, slots=True)
class _Crossing:
    """The cell can be crossed but there was no measured takeoff on this path."""
    cell: CellId
    second_step: tuple[int, int] | None = None


type _Visit = CellId | _Crossing


def _cell(visit: _Visit) -> CellId:
    return visit.cell if isinstance(visit, _Crossing) else visit


def _available_edges(
    grid: NavGridSnapshot, overlay: ObstacleView, policy: RoutePolicy,
) -> Callable[[_Visit], Iterator[tuple[NavEdge, _Visit, Passage]]]:
    """One movement rule for reachability and time-cost search."""
    blocked = policy.forbidden | overlay.blocked
    blocked_xy = {(cell.col, cell.row) for cell in blocked}
    closed = overlay.blocked_steps

    def neighbors(visit: _Visit) -> Iterator[tuple[NavEdge, _Visit, Passage]]:
        cur = _cell(visit)
        for edge in grid.edges_by_src.get(cur, ()):
            nxt = edge.dst
            if (blocked and nxt in blocked) or (closed and (edge.src, nxt) in closed):
                continue
            if isinstance(visit, _Crossing) and edge.kind.changes_level:
                if (edge.kind is not SegmentKind.SINGLE_STEP
                        or visit.second_step != (nxt.col-cur.col, nxt.row-cur.row)):
                    continue
            if edge.kind is SegmentKind.DIAGONAL45:
                if not policy.allow_diagonal or cur.layer != nxt.layer:
                    continue
                if blocked_xy and ((cur.col, nxt.row) in blocked_xy or (nxt.col, cur.row) in blocked_xy):
                    continue
                if closed:
                    sides = (CellId(cur.col, nxt.row, cur.layer), CellId(nxt.col, cur.row, cur.layer))
                    if any((cur, p) in closed or (p, nxt) in closed for p in sides):
                        continue
            if blocked_xy and edge.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
                span = max(abs(nxt.col - cur.col), abs(nxt.row - cur.row))
                if any((round(cur.col + (nxt.col - cur.col) * i / span),
                        round(cur.row + (nxt.row - cur.row) * i / span)) in blocked_xy for i in range(1, span)):
                    continue
            # A cheaper diagonal or a walk along the lip must not dominate
            # the axial arrival that makes a later jump executable.
            cell = grid.cells[nxt]
            if cell.step_seam and not dry_approach(grid, edge):
                second = None
                if edge.kind is SegmentKind.SINGLE_STEP and not isinstance(visit, _Crossing):
                    second = nxt.col-cur.col, nxt.row-cur.row
                yield edge, _Crossing(nxt, second), cell.passage
            else:
                yield edge, nxt, cell.passage

    return neighbors


def patrol_reachability(
    grid: NavGridSnapshot, overlay: ObstacleView, policy: RoutePolicy, start: CellId,
) -> tuple[frozenset[CellId], frozenset[CellId]]:
    """Return reachable cells and the subset from which a patrol can also get back."""
    if not grid.has_walkable(start) or start in overlay.blocked or start in policy.forbidden:
        raise NavPlanError("UnsupportedStart")
    neighbors = _available_edges(grid, overlay, policy)
    reached: set[_Visit] = {start}
    incoming: dict[_Visit, list[_Visit]] = {}
    pending: list[_Visit] = [start]
    while pending:
        src = pending.pop()
        for _, dst, _ in neighbors(src):
            incoming.setdefault(dst, []).append(src)
            if dst not in reached:
                pending.append(dst)
                reached.add(dst)

    # Only reverse edges that were actually allowed on the outward search. A drop
    # or a blocked step may be passable in just one direction.
    returning = {v for v in reached if _cell(v) == start}
    pending.extend(returning)
    while pending:
        for src in incoming.get(pending.pop(), ()):
            if src not in returning:
                pending.append(src)
                returning.add(src)
    return frozenset(map(_cell, reached)), frozenset(map(_cell, returning))


class TimeCostSearch:
    """多高程时间代价 A* 搜索（单位：秒），严格遵守动态障碍、步态与台阶边。"""

    def __init__(self, profile: MotionProfile) -> None:
        self.profile = profile

    def search(
        self,
        grid: NavGridSnapshot,
        overlay: ObstacleView,
        policy: RoutePolicy,
        start: CellId,
        goal: CellId,
    ) -> tuple[tuple[NavEdge, ...], float]:
        if not grid.has_walkable(start) or start in overlay.blocked or start in policy.forbidden:
            raise NavPlanError("UnsupportedStart", f"Start cell {start} is blocked or unwalkable")
        if not grid.has_walkable(goal) or goal in overlay.blocked or goal in policy.forbidden:
            raise NavPlanError("UnsafeEndpoint", f"Goal cell {goal} is blocked or unwalkable")

        if start == goal:
            return ((), 0.0)
        if not grid.may_reach(start, goal):
            raise NavPlanError("NoPath")

        neighbors = _available_edges(grid, overlay, policy)
        speed = self._speed_for_mode(policy.travel_mode)
        meters_per_cell = grid.metadata.spec.meters_per_cell
        inv_speed = 1.0 / max(0.1, speed)
        # The normal time model already charges jumps for their prompt and animation.
        # When testing jumps, allow up to one jump's overhead for a nearby alternative
        # to stairs. This changes route choice only, never the simulated motion or ETA.
        climb = goal.layer - start.layer
        stair_bias = 0.0 if policy.prefer_stairs or not climb else self.profile.jump_duration(1, up=climb > 0)

        def heuristic(a: CellId) -> float:
            d = cell_distance(a.col - goal.col, a.row - goal.row) * meters_per_cell
            return d * inv_speed

        # Arrival direction and a forced stop affect the next key transition.
        # Only arrivals with the same legal continuations can dominate one
        # another. At equal cost keep alternate headings until the next turn.
        Heading = tuple[int, int, bool]
        State = tuple[_Visit, Heading | None]
        origin: State = (start, None)
        seq = 0
        queue: list[tuple[float, int, int, int, float, int, State]] = [(heuristic(start), 0, 0, 0, 0., seq, origin)]
        best: dict[_Visit, float] = {start: 0.}
        scores: dict[State, tuple[float, int, int, int]] = {origin: (0., 0, 0, 0)}
        previous: dict[State, tuple[State, NavEdge]] = {}

        while queue:
            _, caution, turns, breaks, cost, _, state = heapq.heappop(queue)
            visit, incoming = state
            if cost > best[visit] or scores[state] != (cost, caution, turns, breaks):
                continue
            cur = _cell(visit)
            if cur == goal:
                edges: list[NavEdge] = []
                while state != origin:
                    state, edge = previous[state]
                    edges.append(edge)
                edges.reverse()
                return tuple(edges), sum(self._edge_seconds(e, inv_speed, overlay, policy) for e in edges)

            passage = grid.cells[cur].passage
            for edge, arrival, destination in neighbors(visit):
                nxt = edge.dst
                weight = self._edge_seconds(edge, inv_speed, overlay, policy)
                if edge.kind is SegmentKind.STAIR and (nxt.layer - cur.layer) * climb > 0:
                    weight += stair_bias
                seconds = round(cost + weight, 9)
                if seconds > best.get(arrival, math.inf):
                    continue
                stop = edge.kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP, SegmentKind.STAIR)
                heading = (nxt.col - cur.col, nxt.row - cur.row, stop)
                changes = turns + int(incoming is not None and (incoming != heading or incoming[2]))
                dest = (arrival, heading)
                exposure = caution + int(destination.cautious)
                splits = breaks + int(passage != destination)
                if dest in scores and (seconds, exposure, changes, splits) >= scores[dest]:
                    continue
                best[arrival] = seconds
                scores[dest] = seconds, exposure, changes, splits
                previous[dest] = state, edge
                seq += 1
                heapq.heappush(queue, (round(seconds + heuristic(nxt), 8), exposure, changes, splits, seconds, seq, dest))

        raise NavPlanError("NoPath", f"No path from {start} to {goal}")

    def _speed_for_mode(self, mode: TravelMode) -> float:
        if mode is TravelMode.SPRINT:
            return self.profile.sprint_mps
        if mode is TravelMode.SLOW:
            return self.profile.slow_mps
        return self.profile.walk_mps

    def _edge_seconds(
        self, edge: NavEdge, inv_speed: float, overlay: ObstacleView, policy: RoutePolicy,
    ) -> float:
        if edge.kind is SegmentKind.SINGLE_STEP:
            base = self.profile.jump_duration(1, up=(edge.dst.layer >= edge.src.layer))
        else:
            base = edge.length_m * inv_speed
            if edge.kind is SegmentKind.DIAGONAL45:
                base += self.profile.diagonal_penalty_seconds
        risk = overlay.risk_seconds.get(edge.dst, 0.0) if overlay.risk_seconds else 0.0
        if policy.risk_seconds:
            risk += policy.risk_seconds.get(edge.dst, 0.0)
        return max(0.01, base + edge.extra_cost_s + risk)


class RoutePreRehearsalPlanner:
    """分段编译 + 数字孪生前向预演规划器（支持离线 Rehearse 与实机 Live 共用）。"""

    def __init__(self, profile: MotionProfile | None = None) -> None:
        self.profile = profile or MotionProfile()
        self._search = TimeCostSearch(self.profile)

    def rehearse(
        self,
        grid: NavGridSnapshot,
        overlay: ObstacleView,
        request: RouteRequest,
    ) -> RoutePlan:
        if not request.goals:
            raise NavPlanError("NoGoalsProvided", "RouteRequest requires at least one goal")
        if not request.start.position_valid:
            raise NavPlanError("UnsupportedStart", "Start frame position is invalid")

        model = MotionModel(self.profile, meters_per_cell=grid.metadata.spec.meters_per_cell)
        gait_mask = self._gait_mask(request.policy.travel_mode)
        anchor_sim = AnchorPolicy(
            uses_map=grid.metadata.supports_map_ui,
            threshold_meters=self.profile.anchor_meters,
            anchored=True,
            initial_distance_m=max(0.0, float(request.distance_since_fix_m)),
            steady_heading=request.steady_heading,
        )

        pose = request.start.state
        start_cell = grid.metadata.spec.clamp_cell(pose.col, pose.row, pose.layer)
        blocked_all = overlay.blocked | request.policy.forbidden
        if not grid.has_walkable(start_cell) or start_cell in blocked_all:
            snapped = grid.nearest_walkable(GridPoint(pose.col, pose.row), pose.layer, max_radius=3, blocked=blocked_all)
            if snapped is None or snapped in blocked_all:
                target = request.goals[0].cell
                if ((start_cell.col, start_cell.row) == (target.col, target.row)
                        and start_cell.layer != target.layer and grid.has_walkable(target)):
                    raise NavPlanError("ArrivalUnconfirmed")
                raise NavPlanError("UnsupportedStart", f"Start ({pose.col:.1f},{pose.row:.1f}) unsupported")
            start_cell = snapped

        segments: list[RouteSegment] = []
        trajectory: list[TracePoint] = [TracePoint(0.0, pose)]
        goal_end_indices: list[int] = []
        planned_fixes: list[PlannedFix] = []
        elapsed_s = 0.0
        total_cost_s = 0.0
        cur_cell = start_cell

        for goal in request.goals:
            if cur_cell == goal.cell:
                # A snapped start is useful for searching, but cannot confirm
                # arrival, or let a later leg run before this goal is reached.
                if not goal.contains(pose):
                    raise NavPlanError("ArrivalUnconfirmed")
                goal_end_indices.append(len(segments) - 1)
                continue
            check = request.recovery_exit if not segments else None
            if check is not None:
                # Subject the retreat to normal policy checks, then re-observe.
                prefix, cost = self._search.search(grid, overlay, request.policy, cur_cell, check)
                if len(prefix) != 1 or prefix[0].kind is not SegmentKind.AXIS:
                    raise NavPlanError("UnsafeEndpoint")
                tail, remainder = self._search.search(grid, overlay, request.policy, check, goal.cell)
                raw_edges, leg_cost = prefix + tail, cost + remainder
            else:
                raw_edges, leg_cost = self._search.search(grid, overlay, request.policy, cur_cell, goal.cell)
                if request.verify_heading and not segments:
                    check = self._first_checkpoint(grid, raw_edges)
            total_cost_s += leg_cost
            grouped = self._group_edges(grid, raw_edges, pose.camera_yaw_deg, gait_mask, anchor_sim, check)
            # Request a fix on the last safe approach, never on the bridge or jump itself.
            approaches: dict[int, bool] = {}
            safe: int | None = None
            for i, (kind, _, group, terrain) in enumerate(grouped):
                if kind.changes_level or not terrain.can_stop:
                    if safe is not None:
                        approaches[safe] = kind.changes_level or terrain is Passage.SEAM
                    safe = None
                elif grid.cells[group[-1].dst].safe_anchor:
                    safe = i

            for index, (kind, keys, edge_group, passage) in enumerate(grouped):
                seg_dist_m = sum(e.length_m for e in edge_group)
                end_cell = edge_group[-1].dst
                end_nav = grid.get(end_cell)
                end_elev = end_nav.elevation_m if (end_nav and end_nav.elevation_m is not None) else pose.elevation_m
                can_anchor = bool(
                    end_nav is not None
                    and end_nav.safe_anchor
                    and kind not in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP, SegmentKind.TURN, SegmentKind.RESTORE)
                )

                if kind in (SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP):
                    step_count = 2 if kind is SegmentKind.DOUBLE_STEP else 1
                    up = end_cell.layer >= edge_group[0].src.layer
                    dur_s = self.profile.jump_duration(step_count, up=up)
                    pose = model.advance_jump_to(pose, end_cell, end_elev)
                    elapsed_s += dur_s
                    seg = RouteSegment(
                        kind=kind,
                        keys=keys.direction_only,
                        edges=edge_group,
                        pre_turn_ms=0.0,
                        hold_ms=dur_s * 1000.0,
                        expected_seconds=dur_s,
                        expected_end=pose,
                        drift_after_cells=pose.estimated_drift_cells,
                        can_anchor_after=False,
                        passage=Passage.SEAM,
                    )
                    segments.append(seg)
                    trajectory.append(TracePoint(elapsed_s, pose))
                    anchor_sim.queue_layer_change()
                    anchor_sim.evaluate(
                        seg_dist_m,
                        safe_stop=False,
                        suppressed=Suppression.DOUBLE_STEP if step_count == 2 else Suppression.SINGLE_STEP,
                    )
                else:
                    timing = model.ground_timing(pose, keys, seg_dist_m)
                    pose = model.advance_ground(pose, keys, timing.moving_s)
                    pose = replace(
                        pose,
                        col=float(end_cell.col),
                        row=float(end_cell.row),
                        layer=int(end_cell.layer),
                        elevation_m=float(end_elev),
                        speed_mps=0.0,
                        active_keys=KeyMask.NONE,
                    )
                    dur_s = timing.hold_s + timing.pre_turn_ms / 1000.0
                    elapsed_s += dur_s
                    seg = RouteSegment(
                        kind=kind,
                        keys=keys,
                        edges=edge_group,
                        pre_turn_ms=timing.pre_turn_ms,
                        hold_ms=timing.hold_s * 1000.0,
                        expected_seconds=dur_s,
                        expected_end=pose,
                        drift_after_cells=pose.estimated_drift_cells,
                        can_anchor_after=can_anchor,
                        passage=passage,
                    )
                    segments.append(seg)
                    trajectory.append(TracePoint(elapsed_s, pose))

                    permit = anchor_sim.evaluate(
                        seg_dist_m,
                        safe_stop=can_anchor,
                        passage=passage,
                        confirmed_fault=index in approaches or end_cell == check or kind is SegmentKind.STAIR,
                        suppressed=Suppression.NONE if can_anchor else Suppression.NARROW_LANDING,
                        key_target=goal.cell if (goal.key_target and end_cell == goal.cell) else None,
                    )
                    if permit is not None:
                        planned_fixes.append(
                            PlannedFix(
                                after_segment=len(segments) - 1,
                                reason=permit.reason,
                                point=GridPoint(pose.col, pose.row),
                                layer=pose.layer,
                                step_approach=approaches.get(index, False),
                            )
                        )
                        if permit.uses_map:
                            anchor_sim.map_opened(permit)
                        anchor_sim.complete(permit, accepted=True)
                        pose = replace(pose, estimated_drift_cells=0.15)

            if goal.facing_deg is not None and abs(wrap_180(goal.facing_deg - pose.body_yaw_deg)) > self.profile.turn_tolerance_deg:
                face_keys = MotionModel.keys_for_world_bearing(goal.facing_deg, pose.camera_yaw_deg)
                pose = replace(pose, body_yaw_deg=goal.facing_deg, speed_mps=0.0, active_keys=KeyMask.NONE)
                face_s = self.profile.pulse_ms / 1000.0
                elapsed_s += face_s
                segments.append(
                    RouteSegment(
                        kind=SegmentKind.FACE,
                        keys=face_keys,
                        edges=(),
                        pre_turn_ms=0.0,
                        hold_ms=self.profile.pulse_ms,
                        expected_seconds=face_s,
                        expected_end=pose,
                        drift_after_cells=pose.estimated_drift_cells,
                        can_anchor_after=False,
                    )
                )

            goal_end_indices.append(len(segments) - 1)
            cur_cell = goal.cell

        return RoutePlan(
            map_id=grid.metadata.map_id,
            map_revision=grid.metadata.map_revision,
            overlay_version=overlay.version,
            start_seq=request.start.seq,
            profile_id=request.profile_id,
            segments=tuple(segments),
            trajectory=tuple(trajectory),
            goal_end_indices=tuple(goal_end_indices),
            anchors=tuple(planned_fixes),
            total_seconds=elapsed_s,
            cost_seconds=total_cost_s,
            calibrated=True,
        )

    @staticmethod
    def _gait_mask(mode: TravelMode) -> KeyMask:
        # 游戏内 LShift（toggle_run）为切换开关而非按住生效；首版 V2 仅使用 walk / slow 保证孪生速度与实机严格一致。
        if mode is TravelMode.SLOW:
            return KeyMask.CTRL
        return KeyMask.NONE

    @staticmethod
    def _first_checkpoint(grid: NavGridSnapshot, edges: tuple[NavEdge, ...]) -> CellId | None:
        """Check a short displacement on dry ground before committing to a long run."""
        walked = 0.0
        for index, edge in enumerate(edges):
            cell = grid.cells[edge.dst]
            if edge.kind is SegmentKind.SINGLE_STEP:
                break
            walked += edge.length_m
            # Confirm lateral clearance before the next turn at a narrow
            # approach. A slide here otherwise looks like a camera failure.
            cleared = grid.cells[edge.src].passage is Passage.TIGHT and not cell.passage.cautious
            # Never pool two different key directions into a heading sample.
            nxt = edges[index + 1] if index + 1 < len(edges) else None
            bend = nxt and (edge.dst.col - edge.src.col, edge.dst.row - edge.src.row) != (
                nxt.dst.col - nxt.src.col, nxt.dst.row - nxt.src.row,
            )
            if (cleared or bend or walked >= 1.8 - 1e-6) and cell.safe_anchor:
                return edge.dst
        return None

    @staticmethod
    def _group_edges(
        grid: NavGridSnapshot, edges: tuple[NavEdge, ...], camera_yaw_deg: float,
        gait_mask: KeyMask, anchor: AnchorPolicy, checkpoint: CellId | None = None,
    ) -> list[tuple[SegmentKind, KeyMask, tuple[NavEdge, ...], Passage]]:
        """Cut straight stretches at risk boundaries and before the next distance check."""
        out: list[tuple[SegmentKind, KeyMask, list[NavEdge], Passage]] = []
        distance = anchor.distance_m
        landing_pending = False
        for edge in edges:
            b = bearing_deg(edge.src.col, edge.src.row, edge.dst.col, edge.dst.row)
            direction = MotionModel.keys_for_world_bearing(b, camera_yaw_deg)
            terrain = grid.cells[edge.dst].passage
            jump = edge.kind is SegmentKind.SINGLE_STEP
            # A long stretch beyond the seam must not swallow the first
            # stable observation following a jump.
            verify_landing = landing_pending and grid.cells[edge.src].safe_anchor
            landing_pending = jump or (landing_pending and not verify_landing)
            slow = terrain in (Passage.BRIDGE, Passage.BANK) or grid.cells[edge.src].passage is Passage.BRIDGE
            keys = direction if jump else (direction | (KeyMask.CTRL if slow else gait_mask))
            if out:
                prev_kind, prev_keys, previous, prev_terrain = out[-1]
                if jump and prev_kind is SegmentKind.SINGLE_STEP and prev_keys == direction:
                    previous.append(edge)
                    out[-1] = (SegmentKind.DOUBLE_STEP, direction, previous, Passage.SEAM)
                    distance = 0.0
                    continue
                if (not jump and edge.kind is not SegmentKind.STAIR and not verify_landing and edge.src != checkpoint
                        and prev_kind is edge.kind and prev_keys == keys and terrain is prev_terrain
                        and distance < anchor.interval(terrain)):
                    previous.append(edge)
                    distance += edge.length_m
                    continue
            if out and (verify_landing or edge.src == checkpoint or edge.kind is SegmentKind.STAIR
                        or out[-1][0] is SegmentKind.STAIR or distance >= anchor.interval(out[-1][3])) and grid.cells[edge.src].safe_anchor:
                distance = 0.0
            out.append((edge.kind, keys, [edge], terrain))
            distance += edge.length_m
        return [(k, m, tuple(es), t) for k, m, es, t in out]


class RecoveryPolicy:
    """碰撞与受困分级恢复策略（对齐 BPP RecoveryPolicy）。"""

    def __init__(self, *, max_leg_recoveries: int = 5, max_rescues_per_leg: int = 1) -> None:
        self.max_leg_recoveries = max(1, int(max_leg_recoveries))
        self.max_rescues_per_leg = max(0, int(max_rescues_per_leg))
        self._leg_recoveries = 0
        self._leg_rescues = 0

    def begin_new_leg(self) -> None:
        self._leg_recoveries = 0
        self._leg_rescues = 0

    @staticmethod
    def is_safe_dry_standing_cell(grid: NavGridSnapshot, cell: CellId, *, allow_perimeter: bool = False) -> bool:
        nav = grid.get(cell)
        if nav is None or nav.surface is Surface.BLOCKED:
            return False
        if (nav.region & (Region.WATER | Region.OCEAN)) != 0 and (nav.region & Region.BRIDGE) == 0:
            return False
        if not allow_perimeter and nav.narrow:
            return False
        return True

    @staticmethod
    def retreat_options(
        grid: NavGridSnapshot, current: CellId, contact: CellId | None, previous: CellId | None,
        view: ObstacleView, forbidden: frozenset[CellId],
    ) -> list[CellId]:
        """Prefer a verified adjacent position or escape from the lip onto flat ground."""
        def clearance(cell: CellId) -> int:
            space = sum(e.kind is SegmentKind.AXIS and grid.cells[e.dst].safe_anchor
                       and e.dst not in view.blocked and e.dst not in forbidden
                       for e in grid.edges_by_src.get(cell, ()))
            return space + (0 if grid.cells[cell].passage.cautious else 2)

        def projection(dst: CellId, target: CellId | None) -> int:
            if target is None or target.layer != current.layer:
                return 0
            return ((dst.col - current.col) * (target.col - current.col)
                    + (dst.row - current.row) * (target.row - current.row))

        options: list[CellId] = []
        here = grid.cells[current].elevation_m
        if here is None or not grid.cells[current].safe_anchor:
            return options
        for edge in grid.edges_by_src.get(current, ()):
            dst = edge.dst
            node = grid.cells[dst]
            if (edge.kind is not SegmentKind.AXIS or dst == contact or dst.layer != current.layer
                    or dst in view.blocked or dst in forbidden or (current, dst) in view.blocked_steps
                    or not node.safe_anchor or node.elevation_m is None or abs(here - node.elevation_m) > .08):
                continue
            # For a diagonal contact either reverse axis leads away. Require
            # a level, open retreat or all four exits on a tight approach.
            flat_exit = not node.passage.cautious or (
                node.passage is Passage.TIGHT and node.surface is Surface.CLEAR and clearance(dst) == 4
            )
            forward = projection(dst, contact)
            if forward > 0:
                continue
            back = flat_exit and forward < 0 and clearance(dst) >= clearance(current)
            # Project a distant verified approach onto an adjacent legal exit.
            toward = flat_exit and projection(dst, previous) > 0
            if dst == previous or toward or back or clearance(dst) > clearance(current):
                options.append(dst)
        return sorted(options, key=lambda c: (c == previous, projection(c, previous), clearance(c)))

    def decide(
        self,
        grid: NavGridSnapshot,
        assessment: CollisionAssessment,
        *,
        contact_cell: CellId | None,
        recent_verified: list[CellId],
        overlay: SessionObstacleOverlay,
        supports_rescue: bool,
        detour_only: CellId | None = None,
        evidence_id: str | None = None,
    ) -> RecoveryDecision:
        self._leg_recoveries += 1
        if self._leg_recoveries > self.max_leg_recoveries:
            return RecoveryDecision(
                action=RecoveryAction.ABORT,
                reason="RecoveryBudgetExhausted",
                contact_cell=contact_cell,
                overlay_version=overlay.version,
            )

        if detour_only is not None:
            overlay.avoid_temporarily(detour_only)
        elif contact_cell is not None:
            overlay.report_contact(
                contact_cell, evidence_id=evidence_id,
                confirmed=assessment.state in (CollisionState.WALL_STOP, CollisionState.STUCK)
                and assessment.valid_blocks > 0 and assessment.consecutive_low_flow > 0,
            )

        retreat = next(
            (c for c in reversed(recent_verified) if c != contact_cell and self.is_safe_dry_standing_cell(grid, c)),
            None,
        )

        if assessment.state is CollisionState.STUCK and self._leg_recoveries >= 3 and supports_rescue and self._leg_rescues < self.max_rescues_per_leg:
            self._leg_rescues += 1
            return RecoveryDecision(
                action=RecoveryAction.UNSTUCK_NEARBY,
                reason=f"StuckRecovery:{assessment.evidence}",
                contact_cell=contact_cell,
                retreat_cell=retreat,
                overlay_version=overlay.version,
            )

        if retreat is not None:
            return RecoveryDecision(
                action=RecoveryAction.RETREAT_AND_REPLAN,
                reason=f"{assessment.state.value}:TemporaryDetour" if detour_only else f"{assessment.state.value}:{assessment.evidence}",
                contact_cell=contact_cell,
                retreat_cell=retreat,
                overlay_version=overlay.version,
            )

        return RecoveryDecision(
            action=RecoveryAction.BLOCK_AND_REPLAN if contact_cell is not None else RecoveryAction.REPLAN_FROM_FIX,
            reason=f"{assessment.state.value}:NoRetreatCell",
            contact_cell=contact_cell,
            overlay_version=overlay.version,
        )


__all__ = [
    "AnchorPermit",
    "AnchorPolicy",
    "RecoveryPolicy",
    "RoutePreRehearsalPlanner",
    "SessionObstacleOverlay",
    "TimeCostSearch",
]
