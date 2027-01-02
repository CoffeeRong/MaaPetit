"""Standalone horizontal alignment using the tree-chopping tile detector and route controller."""
from __future__ import annotations

from collections.abc import Callable

from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.frame_cache import FrameCache
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.controller import relative_camera
from maapetit.agent.navigation.line_route import YAW_ALIGN_TOL_DEG, align_camera_to_line
from maapetit.agent.tree_chopping.vision import TILE_STYLES, TilePreset, estimate_grid_skew_deg

# Both are roads. The secondary chopping mask rejects connected areas larger than one tile.
_PAVING = TilePreset(
    name="movement_paving",
    label_zh="扇形拼砖路或四方砖路",
    path_ranges=TILE_STYLES["fan_stone"].ranges + TILE_STYLES["square_stone"].ranges,
    chop_ranges=(),
)


# Captures may reuse the same buffer. Cache the reading by frame contents,
# never the previous pass/fail decision (each action supplies its tolerance).
_PAVING_ANGLES = FrameCache[float | None](capacity=3)


def paving_angle(frame: Frame) -> float | None:
    return _PAVING_ANGLES.get_or_compute(
        frame, (_PAVING,), lambda: estimate_grid_skew_deg(frame, preset=_PAVING, require_road_edges=True),
    )


def align_tile_grid(
    runtime: Runtime, expired: Callable[[], bool], *, tolerance: float = YAW_ALIGN_TOL_DEG,
) -> bool:
    """Align to the nearest grid axis without changing pitch or walking."""
    failed = False

    def cancelled() -> bool:
        return failed or runtime.stopped or expired()

    def measure(frame: Frame) -> float | None:
        if cancelled() or frame is None:
            return None
        return paving_angle(frame)

    def rotate(_controller: object, dx: int, dy: int) -> None:
        nonlocal failed
        # Route navigation normally pushes pitch down after exhausting its retries.
        if dy or not dx or cancelled():
            return
        runtime.log(f"地砖网格校准：水平微调 {dx:+d}。")
        if not cancelled() and not relative_camera(runtime.controller, dx, 0, humanize=False):
            failed = True

    if cancelled():
        return False
    skew = align_camera_to_line(
        runtime, runtime._foreground_input(), skew_fn=measure, camera_move_fn=rotate, tol_deg=tolerance,
    )
    if cancelled():
        if failed and not runtime.stopped:
            runtime.log("地砖网格校准失败：镜头操作未成功。")
        return False
    # The upstream helper may return its previous reading on a missing frame.
    if skew is not None and abs(skew) <= tolerance:
        runtime.sleep(0.12)
        if cancelled():
            return False
        skew = measure(runtime.capture())
        if cancelled():
            return False
        if skew is not None and abs(skew) <= tolerance:
            runtime.log(f"地砖网格校准完成：网格偏角 {skew:+.2f}°，复测达到 ±{tolerance:g}°。")
            return True
    if skew is None:
        runtime.log("地砖网格校准失败：未看清两段铺装直边，请露出扇形拼砖路或四方砖路的边缘。")
    else:
        runtime.log(f"地砖网格校准失败：网格偏角 {skew:+.2f}°，未稳定对齐。")
    return False
