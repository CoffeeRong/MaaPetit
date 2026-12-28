"""L2 Navigation V2 闭环感知与定位适配器（连接 L1 ``NavInputLease`` 与 L3 执行器）。

严格遵循 ``agent/next/`` 层边界：
- 仅导入 L1（``nav_input``）与 L2（``nav_perception``）及纯数据契约，不接触 ``Runtime``；
- 为 L3 执行器提供统一的帧采集、光流观测、跳跃提示检测、脱离卡死弹窗读取、M 图两阶段定位与安全键鼠转发。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any

import numpy as np

from maapetit.agent.img_types import Frame
from maapetit.agent.navigation._scan_player import registered_name
from maapetit.agent.navigation.coordinates import IslandCoordinateMapper, IslandElevationProvider
from maapetit.agent.navigation.game_cache import WorldGrid
from maapetit.agent.navigation.map_panorama import ISLAND_2D_CONFIG, IslandPanoramaCache
from maapetit.agent.navigation.nav_evidence import NavigationFrames
from maapetit.agent.navigation.v2_contracts import (
    FixReason,
    GridPoint,
    GroundFlowObservation,
    KeyMask,
    NavGridSnapshot,
    PositionFix,
    RescueText,
    ScreenMetricProfile16x9,
)
from maapetit.agent.next.l1.nav_input import NavInputLease, OwnershipSnapshot

from .nav_perception import (
    GroundFlowEstimator,
    RescueDialogReader,
    StepPromptObserver,
)


@dataclass
class MapLocalizationContext:
    """单岛 M 图视觉配准上下文（由上层加载岛屿缓存后注入，避免 L2 直接读盘）。"""

    pano_bgr: Frame | None
    meta: dict[str, Any]
    tmp_dir: Path
    island_id: str
    planet_name: str
    self_name: str = ""
    terrain_height: Any = None
    terrain_code: Any = None
    resolution_px: float = 16.0
    world_grid: WorldGrid | None = None
    search_hint: tuple[float, float] | None = None


class NavPerceptionBus:
    """L2 统一感知与操作总线：封装 L1 ``NavInputLease`` 并向上给 L3 提供闭环能力。"""

    # 16:9 (1280x720) 手机脱离卡死对话正文 ROI
    _RESCUE_DIALOG_ROI_16X9: tuple[int, int, int, int] = (320, 470, 640, 140)

    def __init__(
        self,
        lease: NavInputLease,
        *,
        flow_estimator: GroundFlowEstimator | None = None,
        prompt_observer: StepPromptObserver | None = None,
        clock_ms: Any = None,
    ) -> None:
        self._lease = lease
        self._flow = flow_estimator or GroundFlowEstimator()
        self._prompt = prompt_observer or StepPromptObserver()
        self._clock_ms = clock_ms if callable(clock_ms) else (lambda: time.perf_counter_ns() // 1_000_000)
        self._flow_ms = 0
        self._frames: NavigationFrames | None = None

    def record_frames(self, run: Path | None) -> None:
        self._frames = NavigationFrames.open(run)

    def checkpoint(self, stage: str = "") -> None:
        """Run between holds. No diagnostics I/O belongs in the release path."""
        if self._frames is None:
            return
        if stage and not self.stopped and not self.focus_lost:
            try:
                image = self._lease.capture_motion_frame(self.now_ms() + 250)
            except (OSError, ValueError, RuntimeError):
                image = None
            self._frames.remember(stage, image, self.now_ms())
        self._frames.flush()

    @property
    def stopped(self) -> bool:
        return self._lease.stopped

    @property
    def profile(self) -> ScreenMetricProfile16x9:
        return self._lease.profile

    @property
    def focus_lost(self) -> bool:
        return self._lease.focus_lost

    def now_ms(self) -> int:
        return int(self._clock_ms())

    def log(self, message: str) -> None:
        self._lease.log(message)

    def capture_frame(self) -> Frame | None:
        return self._lease.capture_frame()

    def reset_ground_flow(self, frame: Frame | None = None) -> None:
        self._flow_ms = self.now_ms()
        self._flow.reset(frame)
        if self._frames:
            self._frames.remember("BeforeMove", frame, self._flow_ms)

    def sample_ground_flow(self, move_keys: KeyMask, deadline_ms: int) -> GroundFlowObservation:
        frame = self._lease.capture_motion_frame(deadline_ms)
        captured = self.now_ms()
        interval_ms = max(1, captured - self._flow_ms)
        if frame is not None:
            self._flow_ms = captured
            if self._frames:
                self._frames.remember("Moving", frame, captured)
        return self._flow.observe(frame, dt_seconds=interval_ms / 1000, move_keys=move_keys)

    def sample_jump_prompt(self, deadline_ms: int) -> tuple[bool, float] | None:
        frame = self._lease.capture_motion_frame(deadline_ms)
        if frame is None:
            return None
        if self._frames:
            self._frames.remember("Jump", frame, self.now_ms())
        return self._prompt.detect_score(frame)

    def read_rescue_dialog(self) -> RescueText:
        raw = self._lease.read_ocr_16x9(self._RESCUE_DIALOG_ROI_16X9)
        return RescueDialogReader.classify_text(raw)

    def key_down_mask(self, keys: KeyMask) -> bool:
        return self._lease.key_down_mask(keys)

    def key_up_mask(self, keys: KeyMask) -> bool:
        return self._lease.key_up_mask(keys)

    def tap_key_mask(self, keys: KeyMask, hold_ms: float = 55.0) -> bool:
        return self._lease.tap_key_mask(keys, hold_ms=hold_ms)

    def send_relative_camera(self, dx: int, dy: int = 0) -> bool:
        return self._lease.send_relative_camera(dx, dy)

    def tap_point_16x9(self, x_1280: int, y_720: int, *, post_delay: float = 0.25) -> bool:
        return self._lease.tap_point_16x9(x_1280, y_720, post_delay=post_delay)

    def wait_slice(self, seconds: float) -> None:
        self._lease.wait_slice(seconds)

    def set_calibration(self, deg_per_mouse_px: float) -> None:
        self._lease.set_calibration(deg_per_mouse_px)

    def read_ownership(self) -> OwnershipSnapshot:
        return self._lease.read_ownership()

    def release_all(self) -> OwnershipSnapshot:
        return self._lease.release_all()

    def locate_via_lease(
        self,
        pano_cache: Any,
        h_rect: Any,
        *,
        self_name: str,
        planet_name: str,
        predicted_xy: tuple[float, float] | None,
        search_hint: tuple[float, float] | None,
        coord_mapper: Any,
    ) -> Any | None:
        return self._lease.locate_on_map(
            pano_cache,
            h_rect,
            self_name=self_name,
            planet_name=planet_name,
            predicted_xy=predicted_xy,
            search_hint=search_hint,
            coord_mapper=coord_mapper,
        )


class TwoStageMapLocalizer:
    """L2 两阶段 M 图定位器（衔接既有视觉配准与 ``MapPanOdometry`` 象限校验）。"""

    def __init__(self, bus: NavPerceptionBus, map_ctx: MapLocalizationContext | None = None) -> None:
        self._bus = bus
        self._ctx = map_ctx
        self._player_name = (registered_name(map_ctx.self_name, map_ctx.planet_name) or "") if map_ctx else ""
        self.map_open_count: int = 0
        self._pano_cache: IslandPanoramaCache | None = None
        self._h_rect: Frame | None = None
        self._coord_mapper: IslandCoordinateMapper | None = None
        self._last_observed: tuple[float, float] | None = None
        if map_ctx is not None and map_ctx.pano_bgr is not None:
            self._prepare_cache(map_ctx)

    def _prepare_cache(self, ctx: MapLocalizationContext) -> None:
        pano = ctx.pano_bgr
        assert pano is not None
        ph, pw = pano.shape[:2]
        pc, h_rect = IslandPanoramaCache.from_memory(
            pano,
            ctx.meta,
            cache_dir=ctx.tmp_dir,
            config=ISLAND_2D_CONFIG,
            runtime_horizontal_scale=1.0,  # 首版仅适配 16:9
        )

        wg = ctx.world_grid or WorldGrid(width=max(1, int(round(pw / max(1.0, ctx.resolution_px)))), height=max(1, int(round(ph / max(1.0, ctx.resolution_px)))))
        self._coord_mapper = IslandCoordinateMapper(
            world_grid=wg,
            cell_px=float(ctx.resolution_px),
            elevation_provider=IslandElevationProvider(
                terrain_height=ctx.terrain_height,
                terrain_code=ctx.terrain_code,
                world_grid_shape=(wg.height, wg.width),
            ),
            island_id=ctx.island_id,
            planet_name=ctx.planet_name,
            pano_size=(pw, ph),
        )
        self._pano_cache = pc
        self._h_rect = h_rect

    def locate(
        self,
        grid: NavGridSnapshot,
        reason: FixReason,
        *,
        predicted: GridPoint | None = None,
    ) -> PositionFix | None:
        if self._ctx is None or self._pano_cache is None or self._h_rect is None:
            return None
        spec = grid.metadata.spec
        pred_xy = spec.cell_to_px(predicted.col, predicted.row) if predicted is not None else None
        if reason is FixReason.RECOVERY and self._last_observed and predicted is not None:
            pred_xy = self._last_observed
        self.map_open_count += 1
        anc = self._bus.locate_via_lease(
            self._pano_cache,
            self._h_rect,
            self_name=self._player_name,
            planet_name=self._ctx.planet_name,
            predicted_xy=pred_xy,
            search_hint=self._ctx.search_hint if reason is FixReason.START and self.map_open_count == 1 else None,
            coord_mapper=self._coord_mapper,
        )
        if anc is None or getattr(anc, "ambiguous", False):
            return None
        name = str(getattr(anc, "discovered_name", "") or "").strip()
        if self._player_name and len(name) >= 2 and name.casefold() != self._player_name.casefold():
            return None
        pt = spec.px_to_cell(float(anc.x), float(anc.y))
        score = float(getattr(anc, "confidence", 0.0) or 0.0)
        if not (0.0 <= score <= 1.0 and -0.5 <= pt.col < spec.width - 0.5
                and -0.5 <= pt.row < spec.height - 0.5):
            return None
        layer: int | None = None
        raw_z = getattr(anc, "z", None)
        elev: float | None = float(raw_z) if isinstance(raw_z, (int, float)) else None
        if elev is not None and np.isfinite(elev):
            layer = int(round(float(elev) / max(0.1, spec.meters_per_cell)))
        else:
            cand = grid.find_cell_at(int(round(pt.col)), int(round(pt.row)))
            if cand is not None:
                layer = cand.id.layer
                elev = cand.elevation_m

        if score >= 0.7 and layer is not None:
            if not self._player_name and len(name) >= 2 and getattr(anc, "source", "") == "arrow":
                self._player_name = name
            self._last_observed = (float(anc.x), float(anc.y))
        err_c = 0.25 if score >= 0.7 else 0.65
        name_only = getattr(anc, "source", "") == "name_only"
        if name_only:
            # Two stable nameplates confirm identity, not the heading or
            # exact foot position underneath a canopy.
            err_c = max(err_c, .60)
        # The prediction residual belongs in the GPS / event history. A trusted
        # observation resets drift even after a substantial position correction.
        return PositionFix(
            point=pt,
            layer=layer,
            elevation_m=elev,
            body_yaw_deg=float(anc.yaw_deg) if not name_only and getattr(anc, "yaw_known", False) else None,
            error_cells=err_c,
            score=score,
            captured_ms=self._bus.now_ms(),
            reason=reason,
            evidence_id=f"mapfix_{self.map_open_count}",
        )


__all__ = [
    "MapLocalizationContext",
    "NavPerceptionBus",
    "TwoStageMapLocalizer",
]
