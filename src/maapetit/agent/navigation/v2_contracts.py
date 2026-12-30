"""Navigation V2 共享纯数据契约、数学工具与多高程栅格适配（零 Runtime / 零行为层依赖）。

设计目标：
- 为 ``maapetit.agent.next`` 的 L1/L2/L3/L4 提供统一、不可变的数据模型（对应 BPP Navigation/V2 Contracts）；
- 统一以 0.6 m 世界栅格 ``(col, row, layer)`` 作为内部规划与孪生坐标系，通过 ``GridSpec`` 与
  ``pano_px`` 无损互转；
- 首版标定档案面向 16:9 视口（``ScreenMetricProfile16x9``）。
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from types import MappingProxyType
from dataclasses import dataclass, field
from enum import Enum, IntFlag
import math
from typing import Any

import numpy as np

from ._grid_topology import TerrainIndex, terrain_neighborhood
from .jump_edges import LEVEL_M, WALK_STEP_TOL
from .terrain_transitions import TerrainTransitions
from .terrain_cost import (
    TERRAIN_BRIDGE,
    TERRAIN_FLAT,
    TERRAIN_RIVER_NARROW,
    TERRAIN_WATER_DEEP,
)
from .weighted_grid import WeightedTraversableGrid


def wrap_180(deg: float) -> float:
    """将角度折叠至 ``[-180, 180)``。"""
    return ((float(deg) + 180.0) % 360.0) - 180.0


def wrap_360(deg: float) -> float:
    """将角度折叠至 ``[0, 360)``。"""
    val = float(deg) % 360.0
    return 0.0 if abs(val - 360.0) < 1e-6 else val


def angle_unit(yaw_deg: float) -> tuple[float, float]:
    """正北顺时针罗盘角 ``yaw_deg``（0°=北 -row, 90°=东 +col）对应的单位向量 ``(dcol, drow)``。"""
    rad = math.radians(float(yaw_deg))
    return (math.sin(rad), -math.cos(rad))


def bearing_deg(col0: float, row0: float, col1: float, row1: float) -> float:
    """两点之间的正北顺时针方位角（度）。"""
    return wrap_360(math.degrees(math.atan2(float(col1) - float(col0), -(float(row1) - float(row0)))))


def cell_distance(dcol: float, drow: float) -> float:
    return math.hypot(float(dcol), float(drow))


class Surface(str, Enum):
    CLEAR = "Clear"
    BUFFER = "Buffer"
    SUPPORTED_EDGE = "SupportedEdge"
    BLOCKED = "Blocked"


class Passage(str, Enum):
    """Terrain around a usable cell. A bridge and a river bank need different stop rules."""

    OPEN = "open"
    ROAD = "road"
    TIGHT = "tight"
    BRIDGE = "bridge"
    BANK = "bank"
    SEAM = "seam"

    @property
    def cautious(self) -> bool:
        return self not in (Passage.OPEN, Passage.ROAD)

    @property
    def can_stop(self) -> bool:
        return self not in (Passage.BRIDGE, Passage.SEAM)


class Region(IntFlag):
    NONE = 0
    LAND = 1
    WATER = 2
    OCEAN = 4
    DOCK = 8
    BRIDGE = 16


class KeyMask(IntFlag):
    NONE = 0
    W = 1 << 0
    A = 1 << 1
    S = 1 << 2
    D = 1 << 3
    SHIFT = 1 << 4
    CTRL = 1 << 5
    SPACE = 1 << 6
    M = 1 << 7
    ESC = 1 << 8

    @property
    def direction_only(self) -> KeyMask:
        return self & (KeyMask.W | KeyMask.A | KeyMask.S | KeyMask.D)

    @property
    def gait_only(self) -> KeyMask:
        return self & (KeyMask.SHIFT | KeyMask.CTRL)


class MotionPhase(str, Enum):
    IDLE = "Idle"
    TURNING = "Turning"
    MOVING = "Moving"
    JUMPING = "Jumping"
    LANDING = "Landing"
    BLOCKED = "Blocked"
    SLIDING = "Sliding"
    WAITING_FOR_PROMPT = "WaitingForPrompt"


class MotionEventKind(str, Enum):
    DOWN = "Down"
    UP = "Up"
    TICK = "Tick"
    CAMERA_DX = "CameraDx"
    JUMP_START = "JumpStart"
    LANDED = "Landed"
    CONTACT = "Contact"
    SETTLED = "Settled"
    FIX = "Fix"
    NORTH_RESET = "NorthReset"
    CAMERA_REFERENCE = "CameraReference"
    PITCH_LOCKED = "PitchLocked"


class FixReason(Enum):
    START = 1
    LONG_DISTANCE = 2
    KEY_TARGET = 3
    RECOVERY = 4


class Suppression(IntFlag):
    NONE = 0
    BODY_TURN = 1 << 0
    CAMERA_TRANSACTION = 1 << 1
    TOOL = 1 << 2
    SINGLE_STEP = 1 << 3
    DOUBLE_STEP = 1 << 4
    NARROW_LANDING = 1 << 5
    RESTORE = 1 << 6


class SegmentKind(str, Enum):
    AXIS = "Axis"
    DIAGONAL45 = "Diagonal45"
    STAIR = "Stair"
    SINGLE_STEP = "SingleStep"
    DOUBLE_STEP = "DoubleStep"
    FACE = "Face"
    TURN = "Turn"
    RESTORE = "Restore"

    @property
    def changes_level(self) -> bool:
        return self in (SegmentKind.STAIR, SegmentKind.SINGLE_STEP, SegmentKind.DOUBLE_STEP)


class CollisionState(str, Enum):
    FREE = "Free"
    WALL_STOP = "WallStop"
    SLIDE = "Slide"
    STUCK = "Stuck"
    UNKNOWN = "Unknown"


class RecoveryAction(str, Enum):
    NONE = "None"
    RETREAT_AND_REPLAN = "RetreatAndReplan"
    BLOCK_AND_REPLAN = "BlockAndReplan"
    REPLAN_FROM_FIX = "ReplanFromFix"
    UNSTUCK_NEARBY = "UnstuckNearby"
    UNSTUCK_ENTRANCE = "UnstuckEntrance"
    ABORT = "Abort"


class RescueIntent(str, Enum):
    INSPECT = "Inspect"
    NORTH_ONLY = "NorthOnly"
    RETURN_TO_ENTRANCE = "ReturnToEntrance"
    CHAIN_TO_ENTRANCE = "ChainToEntrance"
    ANY = "Any"


class RescueText(str, Enum):
    UNKNOWN = "Unknown"
    NEARBY = "Nearby"
    ENTRANCE = "Entrance"
    COOLING = "Cooling"


class TravelMode(str, Enum):
    WALK = "Walk"
    SPRINT = "Sprint"
    SLOW = "Slow"


@dataclass(frozen=True, slots=True)
class CellId:
    col: int
    row: int
    layer: int = 0


@dataclass(frozen=True, slots=True)
class GridPoint:
    col: float
    row: float


@dataclass(frozen=True, slots=True)
class GridSpec:
    width: int
    height: int
    meters_per_cell: float = LEVEL_M
    resolution_px: float = 16.0

    def cell_to_px(self, col: float, row: float) -> tuple[float, float]:
        r = max(1.0, float(self.resolution_px))
        return ((float(col) + 0.5) * r, (float(row) + 0.5) * r)

    def px_to_cell(self, x: float, y: float) -> GridPoint:
        r = max(1.0, float(self.resolution_px))
        return GridPoint(float(x) / r - 0.5, float(y) / r - 0.5)

    def clamp_cell(self, col: float, row: float, layer: int = 0) -> CellId:
        c = max(0, min(self.width - 1, math.floor(col + .5)))
        r = max(0, min(self.height - 1, math.floor(row + .5)))
        return CellId(c, r, int(layer))


@dataclass(frozen=True, slots=True)
class NavCell:
    id: CellId
    surface: Surface
    region: Region
    elevation_m: float | None = 0.0
    cost_weight: float = 1.0
    narrow: bool = False
    step_seam: bool = False
    passage: Passage = Passage.ROAD

    @property
    def safe_anchor(self) -> bool:
        return (not self.narrow and not self.step_seam and self.passage.can_stop
                and not self.region & (Region.BRIDGE | Region.WATER | Region.OCEAN))


@dataclass(frozen=True, slots=True)
class NavEdge:
    src: CellId
    dst: CellId
    length_m: float
    kind: SegmentKind
    extra_cost_s: float = 0.0


@dataclass(frozen=True, slots=True)
class MapMetadata:
    map_id: str
    map_revision: str
    spec: GridSpec
    supports_map_ui: bool = True
    supports_rescue: bool = True
    entrance: CellId | None = None
    planet_name: str = ""


@dataclass(frozen=True)
class NavGridSnapshot:
    """不可变多高程导航栅格快照（适配自 ``WeightedTraversableGrid``）。"""

    metadata: MapMetadata
    cells: Mapping[CellId, NavCell]
    edges_by_src: Mapping[CellId, tuple[NavEdge, ...]]
    layers: tuple[int, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.cells, _Cells):
            object.__setattr__(self, "cells", MappingProxyType(dict(self.cells)))
        if not isinstance(self.edges_by_src, _Edges):
            edges = {key: tuple(value) for key, value in self.edges_by_src.items()}
            object.__setattr__(self, "edges_by_src", MappingProxyType(edges))

    def may_reach(self, source: CellId, target: CellId) -> bool:
        # A custom edge map has no associated proof. Let exact search decide.
        edges = self.edges_by_src
        return not isinstance(edges, _Edges) or edges.may_reach(self.cells, source, target)

    def get(self, cell: CellId) -> NavCell | None:
        return self.cells.get(cell)

    def has_walkable(self, cell: CellId) -> bool:
        c = self.cells.get(cell)
        return c is not None and c.surface is not Surface.BLOCKED

    def find_cell_at(self, col: int, row: int, preferred_layer: int | None = None) -> NavCell | None:
        if preferred_layer is not None:
            return self.cells.get(CellId(col, row, preferred_layer))
        for ly in self.layers:
            hit = self.cells.get(CellId(col, row, ly))
            if hit is not None:
                return hit
        return None

    def nearest_walkable(
        self,
        point: GridPoint,
        layer: int | None = None,
        max_radius: int = 12,
        *,
        blocked: frozenset[CellId] = frozenset(),
    ) -> CellId | None:
        if not (math.isfinite(point.col) and math.isfinite(point.row)):
            return None
        spec = self.metadata.spec
        radius = max(0, int(max_radius))
        origin = spec.clamp_cell(point.col, point.row)
        nearest = self.find_cell_at(origin.col, origin.row, layer)
        if (nearest is not None and nearest.surface is not Surface.BLOCKED and nearest.id not in blocked
                and math.hypot(origin.col-point.col, origin.row-point.row) <= radius):
            return nearest.id
        best: CellId | None = None
        best_d2 = radius * radius
        for r in range(max(0, math.ceil(point.row-radius)), min(spec.height, math.floor(point.row+radius)+1)):
            for c in range(max(0, math.ceil(point.col-radius)), min(spec.width, math.floor(point.col+radius)+1)):
                d2 = (c-point.col)**2 + (r-point.row)**2
                if d2 > best_d2 or (best is not None and d2 == best_d2):
                    continue
                candidate = self.find_cell_at(c, r, layer)
                if candidate and candidate.surface is not Surface.BLOCKED and candidate.id not in blocked:
                    best, best_d2 = candidate.id, d2
        return best


@dataclass(frozen=True, slots=True)
class TwinState:
    col: float
    row: float
    layer: int
    elevation_m: float
    camera_yaw_deg: float
    body_yaw_deg: float
    speed_mps: float
    active_keys: KeyMask
    estimated_drift_cells: float
    camera_offset_from_north_deg: float = 0.0


@dataclass(frozen=True, slots=True)
class TwinFrame:
    seq: int
    mono_ms: int
    state: TwinState
    phase: MotionPhase
    position_valid: bool = True
    north_trusted: bool = True
    pitch_locked: bool = True
    body_known: bool = True
    overlay_version: int = 0


@dataclass(frozen=True, slots=True)
class MotionEvent:
    seq: int
    mono_ms: int
    kind: MotionEventKind
    keys: KeyMask = KeyMask.NONE
    camera_dx: float = 0.0
    # None derives an interval from timestamps. Explicit zero is a stationary sample.
    dt_seconds: float | None = None
    landing: CellId | None = None
    fix: PositionFix | None = None
    camera_yaw_deg: float | None = None


@dataclass(frozen=True, slots=True)
class PositionFix:
    point: GridPoint
    layer: int | None
    elevation_m: float | None
    body_yaw_deg: float | None
    error_cells: float
    score: float
    captured_ms: int
    reason: FixReason = FixReason.LONG_DISTANCE
    evidence_id: str = ""

    @property
    def reliable(self) -> bool:
        """A coarse search result must not authorize a transition or finish a leg."""
        return self.layer is not None and .70 <= self.score <= 1.0 and 0 <= self.error_cells <= .65


@dataclass(frozen=True, slots=True)
class CameraReceipt:
    receipt_id: int
    before_deg: float
    sent_dx: tuple[int, ...]
    profile_id: str
    requested_deg: float = 0.0
    completed: bool = True

    @property
    def net_dx(self) -> int:
        return sum(self.sent_dx)


@dataclass(frozen=True, slots=True)
class NavGoal:
    cell: CellId
    tolerance_cells: float = 0.75
    key_target: bool = True
    facing_deg: float | None = None
    allow_perimeter_stop: bool = False

    def contains(self, state: TwinState) -> bool:
        return (
            state.layer == self.cell.layer
            and cell_distance(state.col - self.cell.col, state.row - self.cell.row) <= self.tolerance_cells
        )


@dataclass(frozen=True)
class RoutePolicy:
    allow_diagonal: bool = True
    travel_mode: TravelMode = TravelMode.WALK
    forbidden: frozenset[CellId] = frozenset()
    risk_seconds: dict[CellId, float] = field(default_factory=dict)
    allow_map_fix_in_view: bool = False
    prefer_stairs: bool = True


@dataclass(frozen=True)
class RouteSegment:
    kind: SegmentKind
    keys: KeyMask
    edges: tuple[NavEdge, ...]
    pre_turn_ms: float
    hold_ms: float
    expected_seconds: float
    expected_end: TwinState
    drift_after_cells: float
    can_anchor_after: bool
    turn_deg: float = 0.0
    turn_pair_id: int | None = None
    passage: Passage = Passage.ROAD

    @property
    def length_m(self) -> float:
        return sum(e.length_m for e in self.edges)

    def distance_from(self, state: TwinState, meters_per_cell: float) -> float:
        """Use the along-track component of a fresh fix, including fractional cells."""
        if not self.edges or self.kind not in (SegmentKind.AXIS, SegmentKind.DIAGONAL45):
            return self.length_m
        first, last = self.edges[0].src, self.edges[-1].dst
        if first.layer != state.layer or first.layer != last.layer:
            return self.length_m
        dx, dy = last.col - first.col, last.row - first.row
        span = math.hypot(dx, dy)
        if span == 0:
            return self.length_m
        offset = ((state.col - first.col) * dx + (state.row - first.row) * dy) / span
        # A larger correction requires re-planning, never a longer blind stride.
        return max(0., self.length_m - max(-.45, min(.55, offset)) * meters_per_cell)

    def traversed_cells(self) -> tuple[CellId, ...]:
        """按行进顺序返回本航段依次进入的全部目标格。"""
        return tuple(e.dst for e in self.edges)

    def landing_cell(self) -> CellId | None:
        """返回本航段最终落脚格；原地转向/转镜段无格边时返回 None。"""
        return self.edges[-1].dst if self.edges else None

    def entry_edge(self) -> NavEdge | None:
        """返回本航段入口边（用于无跳跃提示时精准封堵失败跳边）。"""
        return self.edges[0] if self.edges else None

    def contact_cell_near(self, col: float | None, row: float | None) -> CellId | None:
        """按当前估计位置反推最可能发生碰撞的前方格；位置未知时退回入口目标格。"""
        if not self.edges:
            return None
        if col is None or row is None or not (math.isfinite(col) and math.isfinite(row)):
            return self.edges[0].dst
        best = min(
            self.edges,
            key=lambda e: cell_distance(e.src.col - col, e.src.row - row),
        )
        return best.dst


@dataclass(frozen=True, slots=True)
class TracePoint:
    t_seconds: float
    pose: TwinState


@dataclass(frozen=True, slots=True)
class PlannedFix:
    after_segment: int
    reason: FixReason
    point: GridPoint
    layer: int
    step_approach: bool = False


@dataclass(frozen=True)
class RoutePlan:
    map_id: str
    map_revision: str
    overlay_version: int
    start_seq: int
    profile_id: str
    segments: tuple[RouteSegment, ...]
    trajectory: tuple[TracePoint, ...]
    goal_end_indices: tuple[int, ...]
    anchors: tuple[PlannedFix, ...]
    total_seconds: float
    cost_seconds: float
    calibrated: bool = True

    def exit_after_progress(self, first: int, last: int, origin: CellId, current: CellId) -> NavEdge | None:
        """Only an uninterrupted, level, straight walk identifies a possible blocked exit.

        A change of speed can split a walk into several holds. Validate all
        the completed holds since the last fix, including both endpoints.
        """
        if not 0 <= first <= last < len(self.segments) or current == origin:
            return None
        departure = self.segments[first].entry_edge()
        if departure is None:
            return None
        dx, dy = departure.dst.col - origin.col, departure.dst.row - origin.row
        if max(abs(dx), abs(dy)) != 1:
            return None
        kind = SegmentKind.DIAGONAL45 if dx and dy else SegmentKind.AXIS
        expected = origin
        contact = None
        for i in range(first, last+1):
            segment = self.segments[i]
            if segment.kind != kind or not segment.edges:
                return None
            for edge in segment.edges:
                if (edge.kind != kind or edge.src != expected or edge.dst.layer != origin.layer
                        or edge.dst.col != expected.col + dx or edge.dst.row != expected.row + dy):
                    return None
                if expected == current:
                    contact = edge
                expected = edge.dst
        return contact


@dataclass(frozen=True)
class RouteRequest:
    start: TwinFrame
    goals: tuple[NavGoal, ...]
    policy: RoutePolicy = field(default_factory=RoutePolicy)
    profile_id: str = "16x9-default"
    distance_since_fix_m: float = 0.0
    verify_heading: bool = False
    recovery_exit: CellId | None = None
    steady_heading: bool = False


@dataclass(frozen=True, slots=True)
class Arrival:
    goal: NavGoal
    pose: TwinFrame
    fix: PositionFix | None
    error_cells: float
    safe_dry_standing: bool = True


@dataclass(frozen=True)
class ObstacleView:
    version: int
    blocked: frozenset[CellId]
    risk_seconds: dict[CellId, float]
    blocked_steps: frozenset[tuple[CellId, CellId]]


@dataclass(frozen=True, slots=True)
class GroundFlowObservation:
    is_known: bool
    forward_norm_per_sec: float
    lateral_norm_per_sec: float
    dt_seconds: float
    valid_blocks: int
    is_suppressed: bool = False
    reason: str = ""


@dataclass(frozen=True, slots=True)
class CollisionAssessment:
    state: CollisionState
    forward_ratio: float
    mean_lateral_norm_per_sec: float
    cumulative_lateral_norm: float
    valid_blocks: int
    consecutive_low_flow: int
    consecutive_slide: int
    consecutive_unknown: int
    evidence: str = ""

    @property
    def camera_yaw_delta_deg(self) -> float:
        # 硬不变量：碰撞分类绝不篡改镜头航向
        return 0.0


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    action: RecoveryAction
    reason: str
    contact_cell: CellId | None = None
    retreat_cell: CellId | None = None
    overlay_version: int = 0


@dataclass(frozen=True, slots=True)
class StepJumpTriggerRecord:
    step_index: int
    prompt_score: float
    down_ms: int
    up_ms: int
    disappeared_confirmed: bool
    relit_confirmed: bool


@dataclass(frozen=True)
class StepSequenceResult:
    succeeded: bool
    failure_code: str | None
    expected_steps: int
    executed_steps: int
    triggers: tuple[StepJumpTriggerRecord, ...]
    map_opens: int = 0
    evidence: str = ""


@dataclass(frozen=True, slots=True)
class ScreenMetricProfile16x9:
    """首版 16:9 视口标定档案（供 ReversibleCamera 与 L2 16:9 ROI 使用）。"""

    profile_id: str = "16x9-default"
    base_width: int = 1280
    base_height: int = 720
    # 默认换算：与 MaaPetit 默认 deg_per_mouse_px=0.046/0.0536 兼容，可被本岛 calibration.json 覆盖
    deg_per_mouse_px: float = 0.053618
    yaw_sign: int = 1
    max_step_dx: int = 18
    yaw_interval_ms: float = 8.54
    camera_settle_ms: float = 350.0


class NavPlanError(RuntimeError):
    """规划阶段可预期结构化失败（携带机器可读 ``code``）。"""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = str(code)


class _Cells(Mapping[CellId, NavCell]):
    """Iteration lists every walkable key, independent of which cells search has visited."""

    def __init__(self, topology: TerrainIndex, spec: GridSpec, build: Callable[[CellId], NavCell]):
        self._topology = topology
        self._width = spec.width
        self._build = build
        self._cache: list[NavCell | None] = [None] * (spec.width * spec.height)

    def __len__(self) -> int:
        return len(self._topology)

    def _key(self, i: int) -> CellId:
        row, col = divmod(i, self._width)
        return CellId(col, row, self._topology.layer(i))

    def __iter__(self) -> Iterator[CellId]:
        for i in self._topology.indices():
            yield self._key(i)

    def index(self, key: CellId) -> int:
        if not isinstance(key, CellId):
            raise KeyError(key)
        return self._topology.index(key.col, key.row, key.layer)

    def __getitem__(self, key: CellId) -> NavCell:
        return self.at(self.index(key))

    def at(self, i: int) -> NavCell:
        cell = self._cache[i]
        if cell is None:
            cell = self._cache[i] = self._build(self._key(i))
        return cell


class _Edges(Mapping[CellId, tuple[NavEdge, ...]]):
    def __init__(self, cells: _Cells, topology: TerrainIndex, spec: GridSpec,
                 terrain: TerrainTransitions, relief: bytes):
        self._cells = cells
        self._topology = topology
        self._spec = spec
        self._terrain = terrain
        self._relief = relief
        self._cache: dict[CellId, tuple[NavEdge, ...]] = {}

    def __len__(self) -> int:
        return len(self._cells)

    def __iter__(self) -> Iterator[CellId]:
        return iter(self._cells)

    def __getitem__(self, key: CellId) -> tuple[NavEdge, ...]:
        cached = self._cache.get(key)
        if cached is None:
            i = self._cells.index(key)
            cached = self._cache[key] = tuple(self._expand(self._cells.at(i), i))
        return cached

    def may_reach(self, cells: Mapping[CellId, NavCell], start: CellId, goal: CellId) -> bool:
        if cells is not self._cells:
            return True
        return self._topology.may_reach(self._cells.index(start), self._cells.index(goal))

    def _expand(self, source: NavCell, i: int) -> Iterator[NavEdge]:
        src = source.id
        col, row = src.col, src.row
        scale = self._spec.meters_per_cell
        for dc, dr, length, diagonal in self._topology.walks(i):
            v = i + dr * self._spec.width + dc
            landing = self._cells.at(v)
            extra = max(0.0, (landing.cost_weight - 1.0) * .12)
            if landing.id.layer != src.layer:
                if not (source.safe_anchor and landing.safe_anchor and self._terrain.stair(col, row, dc, dr)):
                    continue
                kind = SegmentKind.STAIR
                extra += self._terrain.margin_cost(col, row, dc, dr)
            else:
                kind = SegmentKind.DIAGONAL45 if diagonal else SegmentKind.AXIS
                if self._relief[v]:
                    extra += .09 * length
            yield NavEdge(src, landing.id, length * scale, kind, extra)
        for v, cost in self._topology.jumps(i):
            landing = self._cells.at(v)
            dst = landing.id
            if not source.narrow and not landing.narrow and self._terrain.jump(
                col, row, dst.col-col, dst.row-row, takeoff_seam=source.step_seam, landing_seam=landing.step_seam,
            ):
                yield NavEdge(src, dst, scale, SegmentKind.SINGLE_STEP, max(0.0, cost * .15))


def build_nav_grid_from_weighted(
    grid: WeightedTraversableGrid,
    *,
    map_id: str,
    map_revision: str = "",
    planet_name: str = "",
    meters_per_cell: float = LEVEL_M,
    supports_map_ui: bool = True,
    supports_rescue: bool = True,
) -> NavGridSnapshot:
    """把 MaaPetit 现有 ``WeightedTraversableGrid`` (+ ``HeightTerrain``/``JumpTable``) 适配为 V2 多高程图。"""
    gh, gw = grid.shape
    spec = GridSpec(
        width=gw,
        height=gh,
        meters_per_cell=float(meters_per_cell),
        resolution_px=float(grid.resolution_px),
    )
    height = grid.terrain.height if (grid.terrain is not None and grid.terrain.height.shape == (gh, gw)) else None
    jump_table = grid.terrain.jumps if grid.terrain is not None else None

    if height is not None:
        height = height.copy()
    cost = grid.cost.copy()
    codes = grid.terrain_code.copy()
    seams = grid.jump_mask.copy()
    walkable_mask = np.isfinite(cost)
    # Water and blocked trunks are absent from the walk graph. Keep their
    # neighbourhood when building it so route compilation can still see a bank.
    water = np.isin(codes, (TERRAIN_WATER_DEEP, TERRAIN_RIVER_NARROW))
    clear = (codes == TERRAIN_FLAT) & (cost <= 1.25) & (seams == 0)

    bank, open_area, close_obstacle, relief = terrain_neighborhood(walkable_mask, clear, water, height)

    terrain = TerrainTransitions(height, walkable_mask & ~water & (codes != TERRAIN_BRIDGE))
    topology = TerrainIndex(walkable_mask, height, spec.meters_per_cell, terrain, jump_table)
    padded = np.pad(walkable_mask.astype(np.uint8), 1)
    narrow = (padded[:-2, 1:-1] + padded[2:, 1:-1] + padded[1:-1, :-2] + padded[1:-1, 2:]) <= 1

    def make_cell(cid: CellId) -> NavCell:
        col, row = cid.col, cid.row
        tc = int(codes[row, col])
        elev = float(height[row, col]) if height is not None and np.isfinite(height[row, col]) else None
        region = Region.LAND
        if tc == TERRAIN_WATER_DEEP:
            region = Region.OCEAN
        elif tc == TERRAIN_RIVER_NARROW:
            region = Region.WATER
        elif tc == TERRAIN_BRIDGE:
            region = Region.LAND | Region.BRIDGE

        cost_w = float(cost[row, col])
        surface = Surface.CLEAR if cost_w <= 1.25 else Surface.BUFFER
        if int(seams[row, col]) > 0:
            surface = Surface.SUPPORTED_EDGE
        if tc == TERRAIN_BRIDGE:
            passage = Passage.BRIDGE
        elif seams[row, col]:
            passage = Passage.SEAM
        elif bank[row, col]:
            passage = Passage.BANK
        elif relief[row, col] or close_obstacle[row, col] or cost_w > 1.25:
            passage = Passage.TIGHT
        elif open_area[row, col]:
            passage = Passage.OPEN
        else:
            passage = Passage.ROAD
        return NavCell(
            id=cid,
            surface=surface,
            region=region,
            elevation_m=elev,
            cost_weight=max(0.5, cost_w),
            narrow=bool(narrow[row, col]),
            passage=passage,
            step_seam=bool(seams[row, col] > 0),
        )

    cells = _Cells(topology, spec, make_cell)
    edges = _Edges(cells, topology, spec, terrain, relief.tobytes())
    meta = MapMetadata(
        map_id=str(map_id),
        map_revision=str(map_revision),
        spec=spec,
        supports_map_ui=bool(supports_map_ui),
        supports_rescue=bool(supports_rescue),
        planet_name=str(planet_name or map_id),
    )
    return NavGridSnapshot(
        metadata=meta,
        cells=cells,
        edges_by_src=edges,
        layers=topology.levels(),
    )


__all__ = [
    "Arrival",
    "CameraReceipt",
    "CellId",
    "CollisionAssessment",
    "CollisionState",
    "FixReason",
    "GridPoint",
    "GridSpec",
    "GroundFlowObservation",
    "KeyMask",
    "MapMetadata",
    "MotionEvent",
    "MotionEventKind",
    "MotionPhase",
    "NavCell",
    "NavEdge",
    "NavGoal",
    "NavGridSnapshot",
    "NavPlanError",
    "ObstacleView",
    "Passage",
    "PlannedFix",
    "PositionFix",
    "RecoveryAction",
    "RecoveryDecision",
    "Region",
    "RescueIntent",
    "RescueText",
    "RoutePlan",
    "RoutePolicy",
    "RouteRequest",
    "RouteSegment",
    "ScreenMetricProfile16x9",
    "SegmentKind",
    "StepJumpTriggerRecord",
    "StepSequenceResult",
    "Suppression",
    "Surface",
    "TracePoint",
    "TravelMode",
    "TwinFrame",
    "TwinState",
    "angle_unit",
    "bearing_deg",
    "build_nav_grid_from_weighted",
    "cell_distance",
    "wrap_180",
    "wrap_360",
]
