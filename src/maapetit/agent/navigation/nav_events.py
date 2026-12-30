"""Navigation V2 / 通用寻路 GPS 轨迹追踪、结构化事件落盘与缓存地形底图渲染。

作为跨版本公共侧服务放置在 ``maapetit.agent.navigation`` 下，供现有 ``minimap_goto``
与 ``maapetit.agent.next`` 分层寻路框架共同复用（不导入任何行为层或旧 action）。

落盘约定（仅供排障与离线回放）：
- 运行目录：``<cache_root>/navigation/runs/<run_id>/``（自动轮转保留最近 15 次）
  - ``manifest.json``：运行元数据、视口、地图版本与标定档案
  - ``plan.json``：分段/路点规划摘要
  - ``events.jsonl``：逐行结构化事件（StateChanged / FixApplied / Turn / Jump / Recovery / SegmentDone / Stopped）
  - ``summary.json``：汇总里程、M 图打开次数、到达误差、最大/P95 误差与退出键鼠计数
- 磁盘 I/O 失败仅置 ``diagnostics_incomplete = True``，绝不抛出异常或阻断键鼠释放。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
import threading
import time
from typing import TYPE_CHECKING, Any
import uuid

import cv2
import numpy as np

from maapetit.agent.file_io import write_json
from maapetit.agent.img_types import Frame
from .nav_replay import NavReplay
from .terrain_cost import (
    TERRAIN_BRIDGE,
    TERRAIN_BUILDING,
    TERRAIN_CLIFF_1,
    TERRAIN_CLIFF_HIGH,
    TERRAIN_FLAT,
    TERRAIN_RIVER_NARROW,
    TERRAIN_TREE_TRUNK,
    TERRAIN_WATER_DEEP,
)
from .weighted_grid import WeightedTraversableGrid

if TYPE_CHECKING:
    from .v2_contracts import PositionFix

MAX_RETAINED_RUNS: int = 15
DEFAULT_MAX_TRAIL_POINTS: int = 600
DEFAULT_MAX_OBSERVED_FIXES: int = 40
LEVEL_HEIGHT_M: float = 0.60


def default_nav_runs_root(cache_root: Path | str | None = None) -> Path:
    """返回默认寻路运行诊断根目录：``<data_dir>/cache/navigation/runs``。"""
    if cache_root is None:
        from maapetit.agent.runtime_paths import data_directory
        from maapetit.paths import app_root
        base = data_directory(app_root()) / "cache"
    else:
        base = Path(cache_root)
    return base / "navigation" / "runs"


def elevation_to_layer(elevation_m: float | None, *, level_m: float = LEVEL_HEIGHT_M) -> int:
    """将连续高程（米）量化为离散台地层号（0.6 m/层，未知时返回 0）。"""
    if elevation_m is None or not math.isfinite(float(elevation_m)):
        return 0
    return int(round(float(elevation_m) / max(0.1, float(level_m))))


def make_run_id(prefix: str = "nav") -> str:
    """生成时间有序、文件系统安全的运行 ID。"""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    short = uuid.uuid4().hex[:6]
    safe = "".join(c for c in str(prefix) if c.isalnum() or c in ("_", "-"))[:16] or "nav"
    return f"{ts}_{safe}_{short}"


@dataclass(frozen=True)
class ObservedFixRecord:
    """单次 M 图观测定位锚点记录（离散展示，绝不连成连续轨迹）。"""

    seq: int
    pred: tuple[float, float] | None
    obs: tuple[float, float]
    layer: int
    error_cells: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": int(self.seq),
            "pred": [round(float(self.pred[0]), 2), round(float(self.pred[1]), 2)] if self.pred is not None else None,
            "obs": [round(float(self.obs[0]), 2), round(float(self.obs[1]), 2)],
            "layer": int(self.layer),
            "error_cells": round(float(self.error_cells), 3) if math.isfinite(self.error_cells) else 0.0,
            "reason": str(self.reason),
        }


@dataclass
class GpsTrailTracker:
    """实时 GPS 预测轨迹、离散观测锚点与障碍/台阶可视化状态缓冲器。

    坐标统一采用 ``pano_px``（与 ``minimap_state.json`` 一致），附带离散高程层 ``layer``。
    """

    run_id: str = field(default_factory=make_run_id)
    mode: str = "live"
    tile_px: float = 16.0
    min_step_cells: float = 0.25
    max_trail_points: int = DEFAULT_MAX_TRAIL_POINTS
    max_observed_fixes: int = DEFAULT_MAX_OBSERVED_FIXES
    _seq: int = 0
    predicted_trail: list[tuple[float, float, int]] = field(default_factory=list)
    observed_fixes: list[ObservedFixRecord] = field(default_factory=list)
    last_fix_at_ms: int = 0
    hard_obstacles: list[tuple[float, float, int]] = field(default_factory=list)
    soft_obstacles: list[tuple[float, float, int, float]] = field(default_factory=list)
    step_cells: list[tuple[float, float, int]] = field(default_factory=list)
    available_layers: list[int] = field(default_factory=lambda: [0])

    @property
    def sequence(self) -> int:
        return self._seq

    def reset_trail(self) -> None:
        self.predicted_trail.clear()
        self.observed_fixes.clear()
        self.last_fix_at_ms = 0

    def set_available_layers(self, layers: Iterable[int]) -> None:
        uniq = sorted({int(x) for x in layers})
        self.available_layers = uniq if uniq else [0]

    def record_predicted(self, x: float, y: float, *, layer: int = 0, force: bool = False) -> bool:
        """按 ``min_step_cells`` 去抖记录预测轨迹点；坐标非法时忽略。"""
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return False
        ly = int(layer)
        min_step_px = max(0.5, float(self.min_step_cells) * max(1.0, float(self.tile_px)))
        if not force and self.predicted_trail:
            lx, ly_prev, l_layer = self.predicted_trail[-1]
            if l_layer == ly and math.hypot(fx - lx, fy - ly_prev) < min_step_px:
                return False
        self._seq += 1
        self.predicted_trail.append((round(fx, 2), round(fy, 2), ly))
        if len(self.predicted_trail) > max(2, int(self.max_trail_points)):
            del self.predicted_trail[: len(self.predicted_trail) - int(self.max_trail_points)]
        return True

    def at_last_fix(self, x: float, y: float, layer: int) -> bool:
        if not self.observed_fixes:
            return False
        fix = self.observed_fixes[-1]
        return fix.layer == layer and fix.obs == (round(x, 2), round(y, 2))

    def record_fix(
        self,
        *,
        obs_xy: tuple[float, float],
        pred_xy: tuple[float, float] | None = None,
        layer: int = 0,
        error_cells: float | None = None,
        reason: str = "LongDistance",
        seq: int | None = None,
    ) -> ObservedFixRecord | None:
        """记录一次离散 M 图观测锚点（包含预测→观测偏差向量信息）。"""
        ox, oy = float(obs_xy[0]), float(obs_xy[1])
        if not (math.isfinite(ox) and math.isfinite(oy)):
            return None
        clean_pred: tuple[float, float] | None = None
        if pred_xy is not None:
            px, py = float(pred_xy[0]), float(pred_xy[1])
            if math.isfinite(px) and math.isfinite(py):
                clean_pred = (round(px, 2), round(py, 2))
        if error_cells is None:
            if clean_pred is not None:
                err_c = math.hypot(ox - clean_pred[0], oy - clean_pred[1]) / max(1.0, float(self.tile_px))
            else:
                err_c = 0.0
        else:
            err_c = float(error_cells)
        self._seq += 1
        self.last_fix_at_ms = time.time_ns() // 1_000_000
        rec = ObservedFixRecord(
            seq=self._seq if seq is None else int(seq),
            pred=clean_pred,
            obs=(round(ox, 2), round(oy, 2)),
            layer=int(layer),
            error_cells=max(0.0, err_c) if math.isfinite(err_c) else 0.0,
            reason=str(reason),
        )
        self.observed_fixes.append(rec)
        if len(self.observed_fixes) > max(1, int(self.max_observed_fixes)):
            del self.observed_fixes[: len(self.observed_fixes) - int(self.max_observed_fixes)]
        return rec

    def set_obstacles(
        self,
        *,
        hard: Sequence[tuple[float, float, int]] = (),
        soft: Sequence[tuple[float, float, int, float]] = (),
    ) -> None:
        self.hard_obstacles = [
            (round(float(x), 2), round(float(y), 2), int(ly))
            for x, y, ly in hard
            if math.isfinite(float(x)) and math.isfinite(float(y))
        ][:200]
        self.soft_obstacles = [
            (round(float(x), 2), round(float(y), 2), int(ly), round(float(risk), 2))
            for x, y, ly, risk in soft
            if math.isfinite(float(x)) and math.isfinite(float(y)) and math.isfinite(float(risk))
        ][:200]

    def set_step_cells(self, cells: Sequence[tuple[float, float, int]]) -> None:
        self.step_cells = [
            (round(float(x), 2), round(float(y), 2), int(ly))
            for x, y, ly in cells
            if math.isfinite(float(x)) and math.isfinite(float(y))
        ][:120]

    def to_gps_payload(
        self,
        *,
        coordinator_state: str = "Travelling",
        motion_phase: str = "Moving",
        display_layer: int = 0,
        camera_yaw_deg: float = 0.0,
        body_yaw_deg: float = 0.0,
        drift_cells: float = 0.0,
        map_opens: int = 0,
        next_anchor_reason: str = "None",
        segment_index: int = 0,
        segment_total: int = 0,
        segment_kind: str = "",
        base_layer_available: Sequence[str] = ("scan", "cache"),
    ) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mode": str(self.mode),
            "coordinator_state": str(coordinator_state),
            "motion_phase": str(motion_phase),
            "display_layer": int(display_layer),
            "available_layers": list(self.available_layers),
            "camera_yaw_deg": round(float(camera_yaw_deg) % 360.0, 2) if math.isfinite(camera_yaw_deg) else 0.0,
            "body_yaw_deg": round(float(body_yaw_deg) % 360.0, 2) if math.isfinite(body_yaw_deg) else 0.0,
            "drift_cells": round(max(0.0, float(drift_cells)), 3) if math.isfinite(drift_cells) else 0.0,
            "map_opens": max(0, int(map_opens)),
            "next_anchor_reason": str(next_anchor_reason),
            "segment_index": max(0, int(segment_index)),
            "segment_total": max(0, int(segment_total)),
            "segment_kind": str(segment_kind),
            "base_layer_available": [str(x) for x in base_layer_available],
            "predicted_trail": [[x, y, ly] for x, y, ly in self.predicted_trail],
            "observed_fixes": [fix.to_dict() for fix in self.observed_fixes],
            "last_fix_at_ms": self.last_fix_at_ms,
            "hard_obstacles": [[x, y, ly] for x, y, ly in self.hard_obstacles],
            "soft_obstacles": [[x, y, ly, r] for x, y, ly, r in self.soft_obstacles],
            "step_cells": [[x, y, ly] for x, y, ly in self.step_cells],
        }


@dataclass(frozen=True)
class NavRunManifest:
    run_id: str
    case: str
    mode: str
    map_id: str
    map_revision: str = ""
    profile_id: str = "16x9-default"
    viewport_width: int = 1280
    viewport_height: int = 720
    started_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: str = "nav-v2-1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "runId": self.run_id,
            "case": self.case,
            "mode": self.mode,
            "mapId": self.map_id,
            "mapRevision": self.map_revision,
            "profileId": self.profile_id,
            "viewportWidth": int(self.viewport_width),
            "viewportHeight": int(self.viewport_height),
            "startedUtc": self.started_utc,
            "schemaVersion": self.schema_version,
        }


@dataclass(frozen=True)
class NavRunSummary:
    run_id: str
    outcome: str
    failure_code: str | None
    evidence_dir: str
    total_distance_m: float
    map_opens: int
    owned_keys: int
    owned_buttons: int
    in_flight: int
    completed_goals: int
    arrival_error_cells: float | None
    max_error_cells: float | None
    p95_error_cells: float | None
    fix_count: int
    turn_count: int
    jump_count: int
    recovery_count: int
    diagnostics_incomplete: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "runId": self.run_id,
            "outcome": self.outcome,
            "failureCode": self.failure_code,
            "evidenceDir": self.evidence_dir,
            "totalDistanceM": round(float(self.total_distance_m), 3),
            "mapOpens": int(self.map_opens),
            "ownedKeys": int(self.owned_keys),
            "ownedButtons": int(self.owned_buttons),
            "inFlight": int(self.in_flight),
            "completedGoals": int(self.completed_goals),
            "arrivalErrorCells": round(float(self.arrival_error_cells), 3) if self.arrival_error_cells is not None else None,
            "maxErrorCells": round(float(self.max_error_cells), 3) if self.max_error_cells is not None else None,
            "p95ErrorCells": round(float(self.p95_error_cells), 3) if self.p95_error_cells is not None else None,
            "fixCount": int(self.fix_count),
            "turnCount": int(self.turn_count),
            "jumpCount": int(self.jump_count),
            "recoveryCount": int(self.recovery_count),
            "diagnosticsIncomplete": bool(self.diagnostics_incomplete),
        }


def _percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = max(0, min(len(ordered) - 1, int(math.ceil(p * len(ordered))) - 1))
    return ordered[idx]


def _prune_old_runs(root: Path, max_retained: int, protected: Path) -> None:
    if max_retained <= 0 or not root.is_dir():
        return
    try:
        entries = [d for d in root.iterdir() if d.is_dir() and d.resolve() != protected.resolve()]
        entries.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        for old in entries[max(0, max_retained - 1) :]:
            shutil.rmtree(old, ignore_errors=True)
    except OSError:
        return


class NavEventWriter:
    """结构化寻路事件与 GPS 轨迹诊断记录器（I/O 异常不外泄，不阻塞输入释放）。"""

    def __init__(
        self,
        run_id: str | None = None,
        *,
        diagnostics_root: Path | str | None = None,
        cache_root: Path | str | None = None,
        enabled: bool = True,
        max_retained_runs: int = MAX_RETAINED_RUNS,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        raw_id = str(run_id or make_run_id())
        safe_id = "".join(c for c in raw_id if c.isalnum() or c in ("_", "-"))[:64]
        self.run_id = safe_id or make_run_id()
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        self._clock_ms = clock_ms or (lambda: time.perf_counter_ns() // 1_000_000)
        self._replay = NavReplay(self._clock_ms)
        self._ordinal = 0
        self._last_event_ms = 0
        self._map_ms = 0
        self._error_samples: list[float] = []
        self._total_distance_m: float = 0.0
        self._fix_count: int = 0
        self._turn_count: int = 0
        self._jump_count: int = 0
        self._recovery_count: int = 0
        self._closed: bool = False
        self._stream: Any = None
        self.diagnostics_incomplete: bool = False
        self.last_write_error: str | None = None

        root = (
            Path(diagnostics_root)
            if diagnostics_root is not None
            else default_nav_runs_root(cache_root)
        )
        self.evidence_dir: Path | None = (root / self.run_id) if self.enabled else None
        if not self.enabled or self.evidence_dir is None:
            return
        try:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            _prune_old_runs(root, max_retained_runs, self.evidence_dir)
            self._stream = (self.evidence_dir / "events.jsonl").open("a", encoding="utf-8")
        except OSError as exc:
            self._mark_incomplete(exc)

    def __enter__(self) -> NavEventWriter:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        del exc_type, exc, tb
        self.close()

    def write_manifest(self, manifest: NavRunManifest) -> None:
        self._write_json("manifest.json", manifest.to_dict())

    def write_plan(self, plan_payload: dict[str, Any]) -> None:
        self._write_json("plan.json", plan_payload)
        self._write_event({"run": self.run_id, "event": "Plan", "plan": plan_payload})
        self._replay.plan(plan_payload)

    def record_prediction(self, col: float, row: float) -> None:
        self._replay.position(col, row)

    def write_map_observation(
        self, reason: str, elapsed_ms: int, *, located: bool = False, heading: float | None = None, cause: str = "",
        searches: Sequence[tuple[str, dict[str, int]]] = (), fix: PositionFix | None = None,
    ) -> None:
        duration = max(0, int(elapsed_ms))
        phases: dict[str, int] = {}
        invalid = False
        for _, sample in searches:
            for name, ms in sample.items():
                invalid |= ms < 0
                phases[name] = phases.get(name, 0) + ms
        if invalid or sum(phases.values()) > duration:
            # Different clocks must not turn a negative residual into zero.
            phases.clear()
            invalid = True
        self._map_ms += duration
        # FixApplied only contains accepted observations. Keep the numerical
        # evidence from both attempts, including a rejected heading check.
        quality: dict[str, Any] = {}
        if fix is not None:
            located, heading = True, fix.body_yaw_deg
            quality = {
                "score": fix.score if math.isfinite(fix.score) else None,
                "errorCells": fix.error_cells if math.isfinite(fix.error_cells) else None,
                "layer": fix.layer, "reliable": fix.reliable,
            }
        self._write_event({
            "run": self.run_id, "event": "MapObservation", "reason": reason,
            "elapsedMs": duration, "located": located, **quality,
            "yawDeg": heading if heading is not None and math.isfinite(heading) else None,
            "stageMs": phases, "unattributedMs": duration - sum(phases.values()),
            "timingInvalid": invalid, "searchResults": [state for state, _ in searches],
            "cause": cause or reason.lower(), "mandatory": reason != "LONG_DISTANCE",
        })

    def write_state_change(
        self, seq: int, mono_ms: int, from_state: str, to_state: str, detail: str | None = None,
    ) -> None:
        if to_state == "AtGoal":
            self._replay.mark_current("arrival")
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "StateChanged",
            "from": str(from_state),
            "to": str(to_state),
            "detail": detail,
        })

    def write_fix_applied(
        self,
        *,
        seq: int,
        mono_ms: int,
        map_id: str,
        reason: str,
        pred_cell: tuple[float, float, int] | None,
        obs_cell: tuple[float, float, int],
        meters_per_cell: float,
        map_opens: int,
        score: float = 0.0,
        owned_keys: int = 0,
        leg: int = 0,
        segment: int = 0,
    ) -> None:
        dx = (obs_cell[0] - pred_cell[0]) if pred_cell is not None else float("nan")
        dy = (obs_cell[1] - pred_cell[1]) if pred_cell is not None else float("nan")
        has_pred = pred_cell is not None and math.isfinite(dx) and math.isfinite(dy)
        err_cells = math.hypot(dx, dy) if has_pred else 0.0
        with self._lock:
            self._fix_count += 1
            self._replay.mark("fix", obs_cell[0], obs_cell[1])
            self._replay.position(obs_cell[0], obs_cell[1], force=True)
            if has_pred and math.isfinite(err_cells):
                self._error_samples.append(err_cells)
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "FixApplied",
            "map": str(map_id),
            "leg": int(leg),
            "segment": int(segment),
            "reason": str(reason),
            "pred": [round(pred_cell[0], 3), round(pred_cell[1], 3), int(pred_cell[2])] if pred_cell else None,
            "obs": [round(obs_cell[0], 3), round(obs_cell[1], 3), int(obs_cell[2])],
            "deltaCells": [round(dx, 3), round(dy, 3)] if (math.isfinite(dx) and math.isfinite(dy)) else None,
            "errorCells": round(err_cells, 3),
            "errorM": round(err_cells * float(meters_per_cell), 3),
            "mapOpens": int(map_opens),
            "score": round(float(score), 3),
            "ownedKeys": int(owned_keys),
        })

    def write_turn(
        self,
        *,
        seq: int,
        mono_ms: int,
        receipt_id: int,
        requested_deg: float,
        before_deg: float,
        sent_dx: Sequence[int],
        net_dx: int,
        scope: str,
        completed: bool,
    ) -> None:
        with self._lock:
            self._turn_count += 1
            self._replay.mark_current("turn")
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "Turn",
            "receiptId": int(receipt_id),
            "requestedDeg": round(float(requested_deg), 2),
            "beforeDeg": round(float(before_deg), 2),
            "sentDx": [int(v) for v in sent_dx],
            "netDx": int(net_dx),
            "scope": str(scope),
            "completed": bool(completed),
        })

    def write_jump(
        self,
        *,
        seq: int,
        mono_ms: int,
        step_index: int,
        prompt_score: float,
        down_ms: int,
        up_ms: int,
        disappeared: bool,
        relit: bool,
        target_layer: int,
        map_opens: int,
    ) -> None:
        with self._lock:
            self._jump_count += 1
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "Jump",
            "stepIndex": int(step_index),
            "promptScore": round(float(prompt_score), 3),
            "downMs": int(down_ms),
            "upMs": int(up_ms),
            "disappeared": bool(disappeared),
            "relit": bool(relit),
            "targetLayer": int(target_layer),
            "mapOpens": int(map_opens),
        })

    def write_recovery(
        self,
        *,
        seq: int,
        mono_ms: int,
        flow_state: str,
        action: str,
        reason: str,
        contact_cell: tuple[int, int, int] | None = None,
        retreat_cell: tuple[int, int, int] | None = None,
        overlay_version: int = 0,
    ) -> None:
        with self._lock:
            self._recovery_count += 1
            if contact_cell is not None:
                self._replay.mark("collision", contact_cell[0], contact_cell[1])
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "Recovery",
            "flow": str(flow_state),
            "action": str(action),
            "reason": str(reason),
            "contact": list(contact_cell) if contact_cell is not None else None,
            "retreat": list(retreat_cell) if retreat_cell is not None else None,
            "overlayVersion": int(overlay_version),
        })

    def write_heading(
        self, source: str, yaw: float, *, delta: float = 0, expected: float = 0, actual: float = 0,
    ) -> None:
        self._write_event({
            "run": self.run_id, "event": "CameraCheck", "source": source,
            "cameraDeg": round(yaw, 2), "deltaDeg": round(delta, 2),
            "expectedCells": round(expected, 3), "observedCells": round(actual, 3),
        })

    def write_hold(
        self, segment: int, keys: str, target_ms: float, held_ms: float, samples: int, completed: bool, released_ms: int,
    ) -> None:
        self._write_event({
            "run": self.run_id, "event": "GroundHold", "segment": segment, "keys": keys,
            "monoMs": int(released_ms), "downMs": int(released_ms - held_ms),
            "targetMs": round(target_ms, 2), "heldMs": round(held_ms, 2), "samples": samples,
            "completed": completed,
        })

    def write_segment_done(
        self,
        *,
        seq: int,
        mono_ms: int,
        segment_index: int,
        kind: str,
        distance_m: float,
        col: float,
        row: float,
        layer: int,
        drift_cells: float,
        camera_deg: float,
        body_deg: float,
        map_opens: int,
    ) -> None:
        with self._lock:
            self._total_distance_m += max(0.0, float(distance_m))
            self._replay.position(col, row, force=True)
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "monoMs": int(mono_ms),
            "event": "SegmentDone",
            "segment": int(segment_index),
            "kind": str(kind),
            "distanceM": round(max(0.0, float(distance_m)), 3),
            "col": round(float(col), 3),
            "row": round(float(row), 3),
            "layer": int(layer),
            "driftCells": round(float(drift_cells), 3),
            "cameraDeg": round(float(camera_deg), 2),
            "bodyDeg": round(float(body_deg), 2),
            "mapOpens": int(map_opens),
        })

    def write_stopped(
        self,
        *,
        seq: int,
        stop_at_ms: int,
        release_at_ms: int,
        owned_keys: int,
        owned_buttons: int,
        in_flight: int,
        reason: str,
        task_outcome: str | None = None,
    ) -> None:
        self._write_event({
            "run": self.run_id,
            "seq": int(seq),
            "taskOutcome": task_outcome,
            "monoMs": int(release_at_ms),
            "event": "Stopped",
            "stopAt": int(stop_at_ms),
            "releaseAt": int(release_at_ms),
            "drainMs": max(0, int(release_at_ms) - int(stop_at_ms)),
            "ownedKeys": int(owned_keys),
            "ownedButtons": int(owned_buttons),
            "inFlight": int(in_flight),
            "reason": str(reason),
        })

    def write_summary(
        self,
        *,
        outcome: str,
        failure_code: str | None = None,
        map_opens: int = 0,
        owned_keys: int = 0,
        owned_buttons: int = 0,
        in_flight: int = 0,
        completed_goals: int = 0,
        arrival_error_cells: float | None = None,
        total_distance_m: float | None = None,
    ) -> NavRunSummary:
        with self._lock:
            samples = list(self._error_samples)
            dist_m = self._total_distance_m if total_distance_m is None else float(total_distance_m)
            max_err = max(samples) if samples else arrival_error_cells
            p95_err = _percentile(samples, 0.95) if samples else arrival_error_cells
            summary = NavRunSummary(
                run_id=self.run_id,
                outcome=str(outcome),
                failure_code=failure_code,
                evidence_dir=str(self.evidence_dir) if self.evidence_dir is not None else "",
                total_distance_m=dist_m,
                map_opens=int(map_opens),
                owned_keys=int(owned_keys),
                owned_buttons=int(owned_buttons),
                in_flight=int(in_flight),
                completed_goals=int(completed_goals),
                arrival_error_cells=arrival_error_cells,
                max_error_cells=max_err,
                p95_error_cells=p95_err,
                fix_count=self._fix_count,
                turn_count=self._turn_count,
                jump_count=self._jump_count,
                recovery_count=self._recovery_count,
                diagnostics_incomplete=self.diagnostics_incomplete,
            )
        replay = self._replay.finish(outcome in ("Failed", "ReleaseFault"))
        self._write_json("replay.json", replay)
        self._write_json("summary.json", {
            **summary.to_dict(), "replanCount": replay["replanCount"], "elapsedMs": replay["elapsedMs"],
            "mapObservationMs": self._map_ms,
        })
        return summary

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.flush()
                stream.close()
            except OSError as exc:
                self._mark_incomplete(exc)

    def _write_event(self, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._stream is None:
                self.diagnostics_incomplete = True
                return
            try:
                # Input, twin and planner sequences are local to their producers.
                # Preserve their sample time even for a delayed result.
                stamp = int(payload["monoMs"] if "monoMs" in payload else self._clock_ms())
                if stamp < self._last_event_ms:
                    payload["sampleMs"] = stamp
                payload["monoMs"] = max(stamp, self._last_event_ms)
                payload["ordinal"] = self._ordinal + 1
                line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                self._stream.write(line + "\n")
                self._ordinal += 1
                self._last_event_ms = payload["monoMs"]
                self._stream.flush()
            except (OSError, TypeError, ValueError) as exc:
                self._mark_incomplete(exc)

    def _write_json(self, file_name: str, payload: dict[str, Any]) -> None:
        if not self.enabled or self.evidence_dir is None:
            return
        try:
            write_json(self.evidence_dir / file_name, payload)
        except (OSError, TypeError, ValueError) as exc:
            self._mark_incomplete(exc)

    def _mark_incomplete(self, exc: Exception) -> None:
        self.diagnostics_incomplete = True
        self.last_write_error = str(exc)


def render_cache_terrain_image(grid: WeightedTraversableGrid, *, max_side_px: int = 960) -> Frame:
    """将 ``WeightedTraversableGrid`` 渲染为清晰暗色缓存地形底图（BGR uint8）。

    无全景扫图或用户在小地图切换至「缓存层」时作为底图展示，使路径、GPS 轨迹与障碍保持高对比度。
    """
    gh, gw = grid.shape
    if gh <= 0 or gw <= 0:
        return np.full((64, 64, 3), (26, 23, 20), dtype=np.uint8)
    canvas = np.full((gh, gw, 3), (26, 23, 20), dtype=np.uint8)
    tc = grid.terrain_code
    walkable = np.isfinite(grid.cost)

    # BGR 语义色（参考 BPP 战术暗底色板并区分高程层与水体）
    canvas[tc == TERRAIN_WATER_DEEP] = (96, 62, 36)
    canvas[tc == TERRAIN_RIVER_NARROW] = (120, 86, 52)
    canvas[tc == TERRAIN_FLAT] = (54, 64, 54)
    canvas[tc == TERRAIN_BRIDGE] = (74, 92, 118)
    canvas[tc == TERRAIN_CLIFF_1] = (46, 52, 58)
    canvas[tc == TERRAIN_CLIFF_HIGH] = (34, 36, 40)
    canvas[tc == TERRAIN_BUILDING] = (48, 44, 56)
    canvas[tc == TERRAIN_TREE_TRUNK] = (42, 74, 48)
    canvas[~walkable & (tc != TERRAIN_WATER_DEEP) & (tc != TERRAIN_RIVER_NARROW)] = (34, 34, 38)

    # 存在高度场时，按 0.6 m 层高微调可走陆地亮度，直观分辨多层台地。
    if grid.terrain is not None and grid.terrain.height.shape == (gh, gw):
        h = grid.terrain.height
        finite_land = walkable & np.isfinite(h) & (tc != TERRAIN_WATER_DEEP) & (tc != TERRAIN_BRIDGE)
        if np.any(finite_land):
            layers = np.clip(np.round(np.where(finite_land, h, 0.) / LEVEL_HEIGHT_M), -1, 5).astype(np.int32)
            base_b = np.clip(52 + layers * 6, 36, 98).astype(np.uint8)
            base_g = np.clip(62 + layers * 12, 46, 138).astype(np.uint8)
            base_r = np.clip(54 + layers * 8, 40, 108).astype(np.uint8)
            canvas[finite_land, 0] = base_b[finite_land]
            canvas[finite_land, 1] = base_g[finite_land]
            canvas[finite_land, 2] = base_r[finite_land]

    # 可跳台阶边（jump_mask）叠加醒目翠绿点位
    jump_cells = grid.jump_mask > 0
    canvas[jump_cells] = (110, 195, 76)

    scale = max(1, min(6, int(round(max(256, int(max_side_px)) / max(1, max(gw, gh))))))
    out_w = max(1, gw * scale)
    out_h = max(1, gh * scale)
    return cv2.resize(canvas, (out_w, out_h), interpolation=cv2.INTER_NEAREST)


def save_cache_terrain_preview(island_dir: Path, grid: WeightedTraversableGrid) -> Path | None:
    """在岛屿缓存目录原子写出 ``cache_terrain.png``，供小地图双底图切换使用。"""
    if not island_dir.is_dir():
        return None
    img = render_cache_terrain_image(grid)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        return None
    target = island_dir / "cache_terrain.png"
    tmp = island_dir / f".cache_terrain_{time.time_ns()}.tmp"
    try:
        tmp.write_bytes(buf.tobytes())
        for attempt in range(4):
            try:
                tmp.replace(target)
                return target
            except PermissionError:
                if attempt >= 3:
                    raise
                time.sleep(0.02 * (attempt + 1))
        return target
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


__all__ = [
    "DEFAULT_MAX_OBSERVED_FIXES",
    "DEFAULT_MAX_TRAIL_POINTS",
    "GpsTrailTracker",
    "LEVEL_HEIGHT_M",
    "MAX_RETAINED_RUNS",
    "NavEventWriter",
    "NavRunManifest",
    "NavRunSummary",
    "ObservedFixRecord",
    "default_nav_runs_root",
    "elevation_to_layer",
    "make_run_id",
    "render_cache_terrain_image",
    "save_cache_terrain_preview",
]
