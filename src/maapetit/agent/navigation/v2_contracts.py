"""Navigation V2 共享纯数据契约、数学工具与多高程栅格适配（零 Runtime / 零行为层依赖）。

设计目标：
- 为 ``maapetit.agent.next`` 的 L1/L2/L3/L4 提供统一、不可变的数据模型（对应 BPP Navigation/V2 Contracts）；
- 统一以 0.6 m 世界栅格 ``(col, row, layer)`` 作为内部规划与孪生坐标系，通过 ``GridSpec`` 与
  ``pano_px`` 无损互转；
- 首版标定档案面向 16:9 视口（``ScreenMetricProfile16x9``）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntFlag
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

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
        c = max(0, min(self.width - 1, int(round(col))))
        r = max(0, min(self.height - 1, int(round(row))))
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
    cells: dict[CellId, NavCell]
    edges_by_src: dict[CellId, tuple[NavEdge, ...]]
    layers: tuple[int, ...]

    def get(self, cell: CellId) -> NavCell | None:
        return self.cells.get(cell)

    def has_walkable(self, cell: CellId) -> bool:
        c = self.cells.get(cell)
        return c is not None and c.surface is not Surface.BLOCKED

    def find_cell_at(self, col: int, row: int, preferred_layer: int | None = None) -> NavCell | None:
        if preferred_layer is not None:
            hit = self.cells.get(CellId(col, row, preferred_layer))
            if hit is not None:
                return hit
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
        c0 = max(0, min(spec.width - 1, int(round(point.col))))
        r0 = max(0, min(spec.height - 1, int(round(point.row))))
        direct = self.find_cell_at(c0, r0, layer)
        if direct is not None and direct.surface is not Surface.BLOCKED and direct.id not in blocked:
            return direct.id
        best_id: CellId | None = None
        best_d2 = float("inf")
        for rad in range(1, max(1, int(max_radius)) + 1):
            for dr in range(-rad, rad + 1):
                for dc in range(-rad, rad + 1):
                    if abs(dr) != rad and abs(dc) != rad:
                        continue
                    cc, rr = c0 + dc, r0 + dr
                    if not (0 <= cc < spec.width and 0 <= rr < spec.height):
                        continue
                    cand = self.find_cell_at(cc, rr, layer)
                    if cand is None or cand.surface is Surface.BLOCKED or cand.id in blocked:
                        continue
                    d2 = (cc - point.col) ** 2 + (rr - point.row) ** 2
                    if d2 < best_d2:
                        best_d2 = d2
                        best_id = cand.id
            if best_id is not None:
                return best_id
        return None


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


_DIR_8: tuple[tuple[int, int, float, bool], ...] = (
    (0, -1, 1.0, False),
    (1, 0, 1.0, False),
    (0, 1, 1.0, False),
    (-1, 0, 1.0, False),
    (1, -1, math.sqrt(2.0), True),
    (1, 1, math.sqrt(2.0), True),
    (-1, 1, math.sqrt(2.0), True),
    (-1, -1, math.sqrt(2.0), True),
)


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

    cells: dict[CellId, NavCell] = {}
    coord_to_id: dict[tuple[int, int], CellId] = {}
    layers_seen: set[int] = set()

    walkable_mask = np.isfinite(grid.cost)
    # Water and blocked trunks are absent from the walk graph. Keep their
    # neighbourhood when building it so route compilation can still see a bank.
    water = np.isin(grid.terrain_code, (TERRAIN_WATER_DEEP, TERRAIN_RIVER_NARROW))
    clear = (grid.terrain_code == TERRAIN_FLAT) & (grid.cost <= 1.25) & (grid.jump_mask == 0)

    def neighbourhood(mask: NDArray[np.bool_], size: int) -> NDArray[np.bool_]:
        return np.lib.stride_tricks.sliding_window_view(np.pad(mask, size // 2), (size, size))

    bank = neighbourhood(water, 3).any(axis=(-2, -1))
    open_area = neighbourhood(clear, 5).all(axis=(-2, -1))
    close_obstacle = ~neighbourhood(walkable_mask, 3).all(axis=(-2, -1))
    # A flat centre line can still graze a ledge under sub-cell yaw drift.
    # Include height samples on both sides, even outside the walkable graph.
    relief = np.zeros((gh, gw), dtype=bool)
    if height is not None:
        levels = np.where(np.isfinite(height), height, np.nan)
        areas = np.lib.stride_tricks.sliding_window_view(
            np.pad(levels, 2, constant_values=np.nan), (5, 5),
        )
        high = np.fmax.reduce(areas, axis=(-2, -1))
        low = np.fmin.reduce(areas, axis=(-2, -1))
        relief = (high - low) > WALK_STEP_TOL
    for row in range(gh):
        for col in range(gw):
            if not walkable_mask[row, col]:
                continue
            tc = int(grid.terrain_code[row, col])
            elev: float | None = None
            layer = 0
            if height is not None and math.isfinite(float(height[row, col])):
                elev = float(height[row, col])
                layer = int(round(elev / max(0.1, float(meters_per_cell))))
            region = Region.LAND
            if tc == TERRAIN_WATER_DEEP:
                region = Region.OCEAN
            elif tc == TERRAIN_RIVER_NARROW:
                region = Region.WATER
            elif tc == TERRAIN_BRIDGE:
                region = Region.LAND | Region.BRIDGE

            cost_w = float(grid.cost[row, col])
            # 统计 4 邻可走数，识别窄沿
            nb4 = 0
            for dc, dr in ((0, -1), (1, 0), (0, 1), (-1, 0)):
                nc, nr = col + dc, row + dr
                if 0 <= nc < gw and 0 <= nr < gh and walkable_mask[nr, nc]:
                    nb4 += 1
            surface = Surface.CLEAR if cost_w <= 1.25 else Surface.BUFFER
            if int(grid.jump_mask[row, col]) > 0:
                surface = Surface.SUPPORTED_EDGE
            if tc == TERRAIN_BRIDGE:
                passage = Passage.BRIDGE
            elif grid.jump_mask[row, col]:
                passage = Passage.SEAM
            elif bank[row, col]:
                passage = Passage.BANK
            elif relief[row, col] or close_obstacle[row, col] or cost_w > 1.25:
                passage = Passage.TIGHT
            elif open_area[row, col]:
                passage = Passage.OPEN
            else:
                passage = Passage.ROAD
            cid = CellId(col, row, layer)
            cells[cid] = NavCell(
                id=cid,
                surface=surface,
                region=region,
                elevation_m=elev,
                cost_weight=max(0.5, cost_w),
                narrow=(nb4 <= 1),
                passage=passage,
                step_seam=bool(grid.jump_mask[row, col] > 0),
            )
            coord_to_id[(col, row)] = cid
            layers_seen.add(layer)

    terrain = TerrainTransitions(height, walkable_mask & ~water & (grid.terrain_code != TERRAIN_BRIDGE))

    def walkable_step(a: CellId, b: CellId) -> bool:
        ha, hb = cells[a].elevation_m, cells[b].elevation_m
        return (height is None or (ha is not None and hb is not None and abs(hb - ha) <= WALK_STEP_TOL))

    edges_by_src: dict[CellId, list[NavEdge]] = {cid: [] for cid in cells}
    for (col, row), src_id in coord_to_id.items():
        for dc, dr, dist_cells, is_diag in _DIR_8:
            nc, nr = col + dc, row + dr
            dst_id = coord_to_id.get((nc, nr))
            if dst_id is None:
                continue
            if not walkable_step(src_id, dst_id):
                continue
            dst_cell = cells[dst_id]
            if is_diag:
                # Both directed L-shaped alternatives must be ordinary ground.
                # A stair or a jump on either shoulder cannot justify a shortcut.
                side_a = coord_to_id.get((nc, row))
                side_b = coord_to_id.get((col, nr))
                if (terrain.on_grade(col, row) or terrain.on_grade(nc, nr)
                        or not side_a or not side_b or not src_id.layer == side_a.layer == side_b.layer == dst_id.layer
                        or not walkable_step(src_id, side_a) or not walkable_step(side_a, dst_id)
                        or not walkable_step(src_id, side_b) or not walkable_step(side_b, dst_id)):
                    continue
                kind = SegmentKind.DIAGONAL45
            elif dst_id.layer != src_id.layer:
                if (not cells[src_id].safe_anchor or not dst_cell.safe_anchor
                        or not terrain.stair(col, row, dc, dr)):
                    continue
                kind = SegmentKind.STAIR
            else:
                kind = SegmentKind.AXIS
            extra = max(0.0, (dst_cell.cost_weight - 1.0) * 0.12)
            if relief[nr, nc] and kind is not SegmentKind.STAIR:
                # Prefer one more clear row, without disconnecting tight approaches.
                extra += .09 * dist_cells
            if kind is SegmentKind.STAIR:
                extra += terrain.margin_cost(col, row, dc, dr)
            edges_by_src[src_id].append(
                NavEdge(src=src_id, dst=dst_id, length_m=dist_cells * float(meters_per_cell), kind=kind, extra_cost_s=extra)
            )

    # 附加 HeightTerrain.jumps 中的有向台阶跳跃边
    if jump_table is not None:
        for u_idx, succs in jump_table.by_src.items():
            ur, uc = divmod(int(u_idx), gw)
            src_id = coord_to_id.get((uc, ur))
            if src_id is None:
                continue
            for v_idx, j_cost, _j_kind in succs:
                vr, vc = divmod(int(v_idx), gw)
                dst_id = coord_to_id.get((vc, vr))
                if dst_id is None or dst_id == src_id:
                    continue
                source, landing = cells[src_id], cells[dst_id]
                if (source.narrow or landing.narrow or abs(dst_id.layer - src_id.layer) != 1
                        or not terrain.jump(uc, ur, vc - uc, vr - ur,
                                            takeoff_seam=source.step_seam, landing_seam=landing.step_seam)):
                    continue
                dist_m = math.hypot(vc - uc, vr - ur) * float(meters_per_cell)
                edges_by_src[src_id].append(
                    NavEdge(
                        src=src_id,
                        dst=dst_id,
                        length_m=max(float(meters_per_cell), dist_m),
                        kind=SegmentKind.SINGLE_STEP,
                        extra_cost_s=max(0.0, float(j_cost) * 0.15),
                    )
                )

    frozen_edges = {cid: tuple(elist) for cid, elist in edges_by_src.items()}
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
        edges_by_src=frozen_edges,
        layers=tuple(sorted(layers_seen)) if layers_seen else (0,),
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
