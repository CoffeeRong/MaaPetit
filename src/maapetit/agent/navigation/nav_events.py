"""Local observations for minimap navigation. No navigation or input decisions."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import shutil
from threading import RLock
import time
from typing import Any, TextIO
from uuid import uuid4

from maapetit.agent import diagnostics, file_io
from maapetit.agent.img_types import Frame
from maapetit.agent.task_control import TaskStopped, active_session, task_time
from .game_cache_map import redact_sensitive_path_text
from .models import GameWindowClosed

NAV_TELEMETRY_SCHEMA_VERSION = "nav-telemetry-1.0"
MAX_RETAINED_RUNS = 15
DEFAULT_MAX_TRAIL_POINTS = 600
DEFAULT_MAX_OBSERVED_FIXES = 40
DEFAULT_MAX_BARRIERS = 64
DEFAULT_MAX_KEYFRAMES = 12
MAX_PENDING_EVENTS = 4096
LEVEL_HEIGHT_M = 0.60
type Point = tuple[float, float]
type Payload = dict[str, Any]


def default_nav_runs_root(cache_root: Path | str | None = None) -> Path:
    base = (
        Path(cache_root) if cache_root is not None else diagnostics.data_directory(diagnostics.ROOT) / "cache"
    )
    return base / "navigation" / "runs"


def elevation_to_layer(elevation_m: float | None, *, level_m: float = LEVEL_HEIGHT_M) -> int:
    if elevation_m is None or not math.isfinite(elevation_m) or level_m <= 0:
        return 0
    return round(elevation_m / level_m)


def hash_island_id(island_id: str) -> str:
    """Stable replay key. Never persist a player-supplied island name."""
    return "island_" + sha256(island_id.encode()).hexdigest()[:16] if island_id else ""


def default_utc_now() -> datetime:
    return datetime.now(UTC)


def default_wall_ms() -> int:
    return time.time_ns() // 1_000_000


def make_run_id(prefix: str = "goto", *, now_utc: datetime | None = None) -> str:
    stamp = now_utc or default_utc_now()
    if not re.fullmatch("[a-zA-Z_-]+", prefix):
        raise ValueError("invalid run prefix")
    return f"{stamp:%Y%m%d_%H%M%S}_{prefix}_{uuid4().hex[:6]}"


def _active_now() -> float:
    # TaskTime.monotonic waits for focus. Never wait while holding keys or closing.
    session = active_session()
    return session.active_seconds() if session is not None else task_time.monotonic()


@dataclass(frozen=True, slots=True)
class TelemetryClocks:
    wall_mono_fn: Callable[[], float] = time.monotonic
    active_mono_fn: Callable[[], float] = _active_now
    wall_ms_fn: Callable[[], int] = default_wall_ms
    utc_now_fn: Callable[[], datetime] = default_utc_now

    @classmethod
    def for_run(cls, clock: Callable[[], float] | None) -> TelemetryClocks:
        if clock is None:
            return cls()
        return cls(wall_mono_fn=clock, active_mono_fn=clock)

    def timestamp(self) -> int:
        return self.wall_ms_fn()

    def utc(self) -> datetime:
        return self.utc_now_fn()

    def sample(self) -> Point:
        wall = self.wall_mono_fn()
        return wall, wall if self.active_mono_fn is self.wall_mono_fn else self.active_mono_fn()

    def elapsed(self, start: Point) -> tuple[int, int]:
        wall, active = self.sample()
        return round((wall - start[0]) * 1000), round((active - start[1]) * 1000)


@dataclass(frozen=True, slots=True)
class NavRunManifest:
    run_id: str
    task_name: str
    island_id: str
    map_source: str
    allow_game_cache: bool
    cache_policy_source: str
    checkpoint_density: str
    calibration_mode: str
    fixed_camera: bool
    prefer_navmesh: bool
    precision_final_approach: bool
    pano_size: tuple[int, int]
    world_cell_px: float
    grid_resolution_px: float
    meters_per_cell: float
    started_utc: str
    schema_version: str = NAV_TELEMETRY_SCHEMA_VERSION

    def payload(self) -> Payload:
        # Island IDs may be derived from player-supplied names.
        data = asdict(self)
        data["island_id"] = hash_island_id(self.island_id)
        return {re.sub(r"_([a-z])", lambda m: m[1].upper(), k): v for k, v in data.items()}


@dataclass(frozen=True, slots=True)
class MapGeometry:
    size: tuple[int, int]
    cell_px: float
    resolution_px: float
    cell_m: float


@dataclass(frozen=True, slots=True)
class ObservedFixRecord:
    seq: int
    pred: Point | None
    obs: Point
    layer: int
    error_cells: float
    reason: str


class GpsTrailTracker:
    def __init__(self, run_id: str, world_cell_px: float, clocks: TelemetryClocks = TelemetryClocks()):
        self._run = run_id
        self._spacing = world_cell_px * 0.25
        self._clocks = clocks
        self._trail: deque[list[float]] = deque(maxlen=DEFAULT_MAX_TRAIL_POINTS)
        self._fixes: deque[ObservedFixRecord] = deque(maxlen=DEFAULT_MAX_OBSERVED_FIXES)
        self._barriers: list[Payload] = []
        self._seq = 0
        self._last_fix: int | None = None

    def record_predicted(self, x: float, y: float, *, layer: int = 0, force: bool = False) -> bool:
        if not all(map(math.isfinite, (x, y, layer))):
            return False
        if self._trail and not force:
            px, py, prev = self._trail[-1]
            if prev == layer and math.hypot(x - px, y - py) < self._spacing:
                return False
        self._trail.append([x, y, layer])
        return True

    def record_fix(
        self, obs_xy: Point, *, pred_xy: Point | None, layer: int, error_cells: float, reason: str
    ) -> ObservedFixRecord | None:
        if not all(map(math.isfinite, (*obs_xy, *(pred_xy or ()), layer, error_cells))):
            return None
        self._seq += 1
        fix = ObservedFixRecord(self._seq, pred_xy, obs_xy, layer, error_cells, reason)
        self._fixes.append(fix)
        self._last_fix = self._clocks.timestamp()
        return fix

    def set_dynamic_barriers(self, barriers: Sequence[Payload]) -> None:
        fields = ("x", "y", "half_width_m", "hits")
        self._barriers = [
            {k: b[k] for k in (*fields, "kind")} for b in barriers if all(math.isfinite(b[k]) for k in fields)
        ][-DEFAULT_MAX_BARRIERS:]

    def to_gps_payload(
        self, *, phase: str, display_layer: int, map_opens: int, open_loop_dist_m: float, paused_ms: int
    ) -> Payload:
        return dict(
            schema_version=NAV_TELEMETRY_SCHEMA_VERSION,
            run_id=self._run,
            phase=phase,
            display_layer=display_layer,
            map_opens=map_opens,
            open_loop_dist_m=open_loop_dist_m,
            paused_ms=paused_ms,
            last_fix_at_ms=self._last_fix,
            predicted_trail=list(self._trail),
            observed_fixes=[asdict(f) for f in self._fixes],
            dynamic_barriers=self._barriers,
        )


def _completed_run(path: Path) -> bool:
    # Custom roots can contain unrelated manifests or another live run.
    if not re.fullmatch(r"[0-9]{8}_[0-9]{6}_goto_[0-9a-f]{6}", path.name):
        return False
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        return False
    summary = path / "summary.json"
    if summary.is_symlink():
        return False
    data: object = file_io.read_json(summary)
    if not isinstance(data, dict):
        return False
    identity = (data.get("schemaVersion"), data.get("runId"), data.get("runDirName"))
    return identity == (NAV_TELEMETRY_SCHEMA_VERSION, path.name, path.name)


def _prune(root: Path, current: Path) -> None:
    older = [p for p in root.iterdir() if p != current and _completed_run(p)]
    older.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for path in older[MAX_RETAINED_RUNS - 1 :]:
        shutil.rmtree(path)


class NavRunWriter:
    """Only this object owns the event stream, its ordering and I/O failures."""

    def __init__(self, root: Path, run_id: str):
        self._lock = RLock()
        if not re.fullmatch(r"[\w-]+", run_id):
            raise ValueError("invalid run id")
        self._dir = root / run_id
        self._events: TextIO | None = None
        self._ordinal = 0
        self._frames: list[str] = []
        self._summary: Payload | None = None
        self.diagnostics_incomplete = False
        self.last_write_error = ""
        self._ready = False
        self._attempt(self._open)
        if self._ready:
            self._attempt(lambda: _prune(root, self._dir))

    def snapshot_failed(self) -> None:
        with self._lock:
            self.diagnostics_incomplete = True
            self.last_write_error = "SnapshotWriteError"
            if self._summary is not None:
                self.finish(self._summary)

    def event_dropped(self) -> None:
        with self._lock:
            self.diagnostics_incomplete = True
            self.last_write_error = "EventBufferFull"

    def _open(self) -> None:
        if self._dir.parent.is_symlink() or self._dir.parent.is_junction():
            raise ValueError("invalid runs directory")
        self._dir.mkdir(parents=True, exist_ok=False)
        self._ready = True
        self._events = (self._dir / "events.jsonl").open("x", encoding="utf-8")

    def _attempt(self, op: Callable[[], object]) -> None:
        with self._lock:
            try:
                op()
            except (TaskStopped, GameWindowClosed):
                raise
            except Exception as error:
                # Image codecs can raise native exceptions. Never store arbitrary exception text.
                self.diagnostics_incomplete = True
                safe = redact_sensitive_path_text(error)
                code = re.match(r"\[(?:WinError|Errno) \d+\]", safe)
                self.last_write_error = type(error).__name__ + (f" {code[0]}" if code else "")

    def _json(self, name: str, data: Payload) -> None:
        if self._ready:
            file_io.write_json(self._dir / name, data)

    def manifest(self, data: Payload) -> None:
        self._attempt(lambda: self._json("manifest.json", data))

    def event(self, name: str, wall: int, active: int, fields: Payload) -> None:
        def append() -> None:
            if self._events is None:
                return
            event = dict(
                run=self._dir.name,
                ordinal=self._ordinal + 1,
                event=name,
                wallMs=wall,
                activeMs=active,
                **fields,
            )
            line = json.dumps(event, ensure_ascii=False, allow_nan=False)
            self._events.write(line + "\n")
            self._ordinal += 1
            self._events.flush()
            if name == "Plan":
                self._json("plan.json", event)

        self._attempt(append)

    def keyframe(self, tag: str, frame: Frame) -> None:
        def save() -> None:
            if not self._ready or len(self._frames) >= DEFAULT_MAX_KEYFRAMES:
                return
            if tag not in ("stall", "locate_failed", "failed"):
                raise ValueError("invalid frame tag")
            name = f"{len(self._frames):02}_{tag}.jpg"
            # Keep JPEG block boundaries and chroma subsampling outside both masked boxes.
            image = frame.copy()
            height, width = image.shape[:2]
            session = active_session()
            capture_size = session.capture_size if session is not None else None
            for x, y, w, h in diagnostics.uid_boxes(width, height, capture_size):
                image[max(0, y - 16) : y + h + 16, max(0, x - 16) : x + w + 16] = 0
            diagnostics.save_image(self._dir / "frames" / name, image, full_frame=True)
            self._frames.append(name)
            self._json("frames/index.json", {"frames": self._frames})

        self._attempt(save)

    def finish(self, summary: Payload) -> None:
        with self._lock:
            self._summary = summary
            if self._events is not None:
                self._attempt(self._events.close)
                self._events = None
            summary.update(
                runDirName=self._dir.name,
                keyframeCount=len(self._frames),
                diagnosticsIncomplete=self.diagnostics_incomplete,
                lastWriteError=self.last_write_error,
            )
            self._attempt(lambda: self._json("summary.json", summary))


def _focus() -> tuple[int, float]:
    # Only count settled pauses. active_seconds() already excludes an in-flight
    # wait, so elapsed wall minus active can exceed this ledger until end_pause().
    # Never wait for focus or commit a pause on behalf of the controller.
    session = active_session()
    return (session.generation, session.paused_seconds) if session is not None else (0, 0.0)


@dataclass(slots=True)
class GroundSegment:
    mode: str
    wp_index: int
    target_m: float
    executed_m: float
    effective_s: float
    verified: bool
    static: bool
    stalled: bool
    hits: int
    prompt: bool
    retargeted: bool


@dataclass(slots=True)
class Jump:
    index: int
    start: Point
    target_layer: int
    prompt: bool = False
    issued: bool = False
    succeeded: bool = False
    reason: str = "interrupted"

    def record_tap(self, issued: bool) -> bool:
        self.issued = issued
        return issued


class GotoTelemetry:
    def __init__(self, root: Path, *, clocks: TelemetryClocks = TelemetryClocks()):
        self._clocks = clocks
        self._start = clocks.sample()
        self._generation, self._pause_start = _focus()
        self._paused = 0
        now = clocks.utc()
        self.run_id = make_run_id(now_utc=now)
        self.started_utc = now.isoformat()
        self._writer = NavRunWriter(root, self.run_id)
        self._tracker = GpsTrailTracker(self.run_id, 1, clocks)
        self._manifest: NavRunManifest | None = None
        self._counts: Counter[str] = Counter()
        self._errors: list[float] = []
        self._executed = 0.0
        self._map_wall = self._map_active = self._moving = 0
        self._open_loop = 0.0
        self._layer = 0
        self._arrival_error: float | None = None
        self._cell = 1.0
        self._predicted: Point | None = None
        self._pending_chord: tuple[int, float] | None = None
        self._pending_jump: tuple[Jump, Point] | None = None
        self._pending: deque[tuple[str, int, int, Payload]] = deque()
        self._reason = ""

    def configure(self, manifest: NavRunManifest) -> None:
        self._manifest = manifest
        self._cell = max(1e-6, manifest.world_cell_px)
        self._tracker = GpsTrailTracker(self.run_id, self._cell, self._clocks)
        self._writer.manifest(manifest.payload())

    def _emit(self, name: str, *, elapsed: tuple[int, int] | None = None, **fields: Any) -> None:
        self._counts[name] += 1
        wall, active = self._clocks.elapsed(self._start) if elapsed is None else elapsed
        # Sample at the action, but only perform disk I/O at released boundaries.
        # A new observation, plan or stop drains motion events in original order.
        if name in {"GroundSegment", "Jump", "FocusPause"}:
            if len(self._pending) >= MAX_PENDING_EVENTS:
                self._writer.event_dropped()
                return
            self._pending.append((name, wall, active, fields))
            return
        while self._pending:
            self._writer.event(*self._pending.popleft())
        self._writer.event(name, wall, active, fields)

    def sync_focus_pause(self, phase: str) -> None:
        generation, total = _focus()
        paused = max(self._paused, round((total - self._pause_start) * 1000))
        if generation != self._generation or paused > self._paused:
            self._emit(
                "FocusPause",
                generation=generation,
                pausedDeltaMs=paused - self._paused,
                totalPausedMs=paused,
                phase=phase,
            )
            self._generation, self._paused = generation, paused

    def gps(self, phase: str) -> Payload:
        return self._tracker.to_gps_payload(
            phase=phase,
            display_layer=self._layer,
            map_opens=self._counts["MapObservation"],
            open_loop_dist_m=self._open_loop,
            paused_ms=self._paused,
        )

    def locate(
        self,
        reason: str,
        predicted: Point | None,
        locate: Callable[[], Any],
        layer_at: Callable[[float, float], int],
    ) -> Any:
        assert self._manifest is not None
        self.sync_focus_pause(reason)
        self._predicted, self._reason = predicted, reason
        start = self._clocks.sample()
        anchor = None
        try:
            anchor = locate()
            return anchor
        finally:
            wall, active = self._clocks.elapsed(start)
            self._map_wall += wall
            self._map_active += active
            self.sync_focus_pause(reason)
            self._emit(
                "MapObservation",
                reason=reason,
                located=anchor is not None,
                elapsedWallMs=wall,
                elapsedActiveMs=active,
                calibrationMode=self._manifest.calibration_mode,
                allowGameCache=self._manifest.allow_game_cache,
                confidence=getattr(anchor, "confidence", None),
                yawDeg=getattr(anchor, "yaw_deg", None),
                yawKnown=bool(getattr(anchor, "yaw_known", False)),
                obsPx=None if anchor is None else (anchor.x, anchor.y),
                layer=None if anchor is None else layer_at(anchor.x, anchor.y),
            )

    def fix(
        self, pose: Any, speed: float, *, yaw_calibrated: bool = False, speed_updated: bool = False
    ) -> None:
        assert self._manifest is not None
        obs = (pose.x, pose.y)
        self._layer = elevation_to_layer(pose.z)
        self._open_loop = 0.0
        pred = self._predicted
        delta = None if pred is None else (obs[0] - pred[0], obs[1] - pred[1])
        error = 0.0 if delta is None else math.hypot(*delta) / self._cell
        self._tracker.record_predicted(*obs, layer=self._layer, force=True)
        self._tracker.record_fix(obs, pred_xy=pred, layer=self._layer, error_cells=error, reason=self._reason)
        if delta is not None and math.isfinite(error):
            self._errors.append(error)
        self._emit(
            "FixApplied",
            reason=self._reason,
            predPx=pred,
            obsPx=obs,
            deltaPx=delta,
            errorCells=error,
            errorM=error * self._manifest.meters_per_cell,
            layer=self._layer,
            mapOpens=self._counts["MapObservation"],
            yawCalibrated=yaw_calibrated,
            speedUpdated=speed_updated,
            speedMps=speed,
        )

    def keyframe(self, frame: Frame | None, *, stalled: bool, failed: bool) -> None:
        if frame is not None and (stalled or failed):
            self._writer.keyframe("stall" if stalled else "locate_failed", frame)

    def plan(self, path: Any, route: tuple[Point, Point], *, tag: str, planner: str, meters: float) -> None:
        start, goal = route
        self._emit(
            "Plan",
            tag=tag,
            planner=planner,
            reachable=path.reachable,
            waypointCount=len(path.waypoints),
            totalMeters=meters,
            jumpCount=sum(int(w.jump) for w in path.waypoints),
            startPx=start,
            goalPx=goal,
            waypoints=[[w.x, w.y, int(w.jump)] for w in path.waypoints[:256]],
        )

    def _predict(self, pose: Any, distance: float) -> Point:
        self._layer = elevation_to_layer(pose.z)
        self._tracker.record_predicted(pose.x, pose.y, layer=self._layer)
        # The controller's budget excludes continuous steps and resets on retarget.
        # Replay measures distance since the last applied anchor across all modes.
        self._open_loop += distance
        return float(pose.x), float(pose.y)

    def begin_chord(self, index: int, meters: float) -> None:
        # A stop can unwind the controller before it returns a motion estimate.
        # Leave the partial record in memory until inputs have been released.
        self._pending_chord = index, meters

    def ground(self, segment: GroundSegment, pose: Any) -> None:
        self._pending_chord = None
        xy = self._predict(pose, segment.executed_m)
        duration = round(segment.effective_s * 1000)
        self._moving += duration
        self._executed += segment.executed_m
        self._emit(
            "GroundSegment",
            mode=segment.mode,
            wpIndex=segment.wp_index,
            targetM=segment.target_m,
            executedM=segment.executed_m,
            effectiveMoveMs=duration,
            motionVerified=segment.verified,
            staticSceneDetected=segment.static,
            stalled=segment.stalled,
            wallHits=segment.hits,
            promptSeen=segment.prompt,
            retargeted=segment.retargeted,
            posePx=xy,
            layer=self._layer,
            openLoopDistM=self._open_loop,
        )

    def probe(self, result: Any, barriers: Sequence[Any], project: Callable[[Point], Point]) -> None:
        assessment = result.assessment
        barrier = assessment.barrier
        projected = []
        for b in barriers:
            x, y = project(b.center_xz)
            projected.append(dict(x=x, y=y, kind=b.kind.value, half_width_m=b.half_width_m, hits=b.hits))
        self._tracker.set_dynamic_barriers(projected)
        self._emit(
            "AirWallProbe",
            barrierKind=assessment.kind.value,
            suppressJump=assessment.suppress_jump,
            probeMoved=result.probe_moved,
            needsRelocate=result.needs_relocate,
            retargeted=result.retarget_cmd is not None,
            barrierCenterPx=project(barrier.center_xz) if barrier else None,
            halfWidthM=barrier.half_width_m if barrier else None,
            hits=barrier.hits if barrier else assessment.same_wall_hits,
        )

    def begin_jump(self, jump: Jump) -> None:
        self._pending_jump = jump, self._clocks.sample()

    def jump(self, jump: Jump, pose: Any, distance: float, elapsed: float) -> None:
        self._pending_jump = None
        self._emit_jump(jump, self._predict(pose, distance), round(elapsed * 1000))

    def _emit_jump(self, jump: Jump, end: Point | None, elapsed_ms: int) -> None:
        self._emit(
            "Jump",
            wpIndex=jump.index,
            promptVisible=jump.prompt,
            issued=jump.issued,
            succeeded=jump.succeeded,
            reason=jump.reason,
            startPx=jump.start,
            endPx=end,
            targetLayer=jump.target_layer,
            elapsedActiveMs=elapsed_ms,
        )

    def arrived(self, goal: Point, position: Point) -> None:
        self._arrival_error = math.dist(goal, position) / self._cell

    def finish(self, outcome: str, reason: str, reached: int, final: Point | None) -> None:
        self.sync_focus_pause("finish")
        if self._pending_jump is not None:
            jump, start = self._pending_jump
            self._pending_jump = None
            self._emit_jump(jump, final, self._clocks.elapsed(start)[1])
        if self._pending_chord is not None:
            index, meters = self._pending_chord
            self._emit(
                "GroundSegment", mode="chord", wpIndex=index, targetM=meters,
                executedM=None, effectiveMoveMs=None, motionVerified=False, staticSceneDetected=None,
                stalled=None, wallHits=None, promptSeen=None, retargeted=False, posePx=final,
                layer=self._layer, openLoopDistM=self._open_loop, interrupted=True,
            )
        wall, active = self._clocks.elapsed(self._start)
        totals = dict(
            outcome=outcome,
            reason=reason,
            reachedTargets=reached,
            wallElapsedMs=wall,
            activeElapsedMs=active,
            pausedMs=self._paused,
        )
        self._emit("Stopped", elapsed=(wall, active), **totals, finalPx=final, finalLayer=self._layer)
        errors = sorted(self._errors)
        self._writer.finish(
            dict(
                **totals,
                schemaVersion=NAV_TELEMETRY_SCHEMA_VERSION,
                runId=self.run_id,
                islandId=hash_island_id(self._manifest.island_id) if self._manifest is not None else "",
                focusPauseCount=self._counts["FocusPause"],
                mapObservationWallMs=self._map_wall,
                mapObservationActiveMs=self._map_active,
                movingActiveMs=self._moving,
                mapOpens=self._counts["MapObservation"],
                planCount=self._counts["Plan"],
                fixCount=self._counts["FixApplied"],
                jumpCount=self._counts["Jump"],
                airWallProbeCount=self._counts["AirWallProbe"],
                totalExecutedM=self._executed,
                arrivalErrorCells=self._arrival_error,
                maxErrorCells=errors[-1] if errors else None,
                p95ErrorCells=errors[math.ceil(len(errors) * 0.95) - 1] if errors else None,
            )
        )

    def snapshot_failed(self) -> None:
        self._writer.snapshot_failed()

    def map_ready(
        self, island_id: str, source: str, geometry: MapGeometry, *, density: str, mode: str
    ) -> None:
        assert self._manifest is not None
        if mode not in {"grid_diff", "axis_intersection", "image_recognition"}:
            mode = "unknown"
        self.configure(
            replace(
                self._manifest,
                island_id=island_id,
                map_source=source,
                pano_size=geometry.size,
                world_cell_px=geometry.cell_px,
                grid_resolution_px=geometry.resolution_px,
                meters_per_cell=geometry.cell_m,
                checkpoint_density=density,
                calibration_mode="grid_diff" if source == "game_cache" else mode,
            )
        )
