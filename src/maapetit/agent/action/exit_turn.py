"""Direct horizontal turns with bounded corrections from visible ground axes."""
from __future__ import annotations

from collections.abc import Callable
import math
import os

import cv2
import numpy as np

from maapetit.agent import diagnostics
from maapetit.agent.action.grid_alignment import paving_angle
from maapetit.agent.action.white_line_alignment import stripe_angle
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.controller import relative_camera
from maapetit.agent.runtime_paths import data_directory
from maapetit.paths import app_root


def _save_view(runtime: Runtime, name: str, frame: Frame) -> None:
    if os.environ.get("PI_MAAPETIT_DEV_MODE", "").strip() != "1":
        return
    path = data_directory(app_root()) / "debug" / "vision" / f"exit_turn_{name}.png"
    try:
        diagnostics.save_image(path, frame, full_frame=True)
    except OSError as error:
        runtime.log(f"转身诊断图 {name} 保存失败：{error}", detail=True)
    else:
        runtime.log(f"已保存转身诊断图 debug/vision/{path.name}。", detail=True)


def _axis(frame: Frame, kind: str = "") -> tuple[str, float] | None:
    # Keep the same measurement throughout a correction. Image slope and
    # perspective-corrected tile yaw use different units off the central axis.
    if kind != "地砖":
        report: list[str] = []
        angle = stripe_angle(frame, report.append)
        if angle is not None:
            return "白线", angle
        if kind or report:
            return None
    angle = paving_angle(frame)
    return None if angle is None else ("地砖", angle)


def _pan(runtime: Runtime, dx: int, stopped: Callable[[], bool]) -> bool:
    return not stopped() and relative_camera(runtime.controller, dx, 0, humanize=False)


def turn_camera(
    runtime: Runtime, degrees: float, expired: Callable[[], bool], ppd: float, *, exiting: bool = False,
) -> bool:
    def stopped() -> bool:
        return runtime.stopped or expired()

    if stopped() or not math.isfinite(ppd) or ppd <= 0:
        return False
    origin = None
    target = None
    if degrees % 90 == 0:
        origin = runtime.capture()
        if origin is None or not origin.size or stopped():
            return False
        origin = origin.copy()
        if exiting:
            _save_view(runtime, "origin", origin)
            if float(np.std(origin)) < 2:
                runtime.log("出门画面为空，停止转身。")
                return False
        else:
            target = _axis(origin)

    pixels = round(degrees * ppd)
    runtime.log(f"水平转向：目标 {degrees:+g}°，预计位移 {pixels:+d} 像素。")
    remaining = pixels
    while remaining:
        dx = max(-120, min(120, remaining))
        if not _pan(runtime, dx, stopped):
            return False
        remaining -= dx
        runtime.sleep(0.06)
    if stopped():
        return False
    runtime.sleep(0.4 if exiting else 0.2)
    if stopped():
        return False
    if not exiting and target is None:
        if origin is not None:
            runtime.log("起始画面缺少可用参照，已按灵敏度转动，角度未复核。")
        return True

    # After a full revolution the expected view is the original one.
    return _correct_axis(runtime, stopped, ppd, target, None if abs(degrees) == 360 else origin, exiting=exiting)


def _correct_axis(
    runtime: Runtime, stopped: Callable[[], bool], ppd: float,
    target: tuple[str, float] | None, origin: Frame | None, *, exiting: bool,
) -> bool:
    # A front door faces the ground grid. Ordinary turns keep the initial
    # skew instead of snapping a deliberate offset to the nearest axis.
    kind, wanted = target or ("", 0.0)
    gain = ppd
    last_error = None
    last_dx = stable = misses = travelled = 0
    for attempt in range(16):
        if stopped():
            return False
        frame = runtime.capture()
        if frame is None or not frame.size or stopped():
            return False
        if exiting and attempt == 0:
            _save_view(runtime, "landing", frame)
        if attempt == 0 and origin is not None:
            if origin.shape != frame.shape:
                return False
            diff = cv2.absdiff(origin, frame)
            h, w = diff.shape[:2]
            if float(diff[h//4:3*h//4, w//8:7*w//8].mean()) < 2:
                runtime.log("转向前后画面几乎相同，无法确认镜头已转动。")
                return False
        reading = _axis(frame, kind)
        if reading is None:
            stable = 0
            misses += 1
            if misses < 3:
                runtime.sleep(0.18)
                continue
            if not exiting and not travelled:
                runtime.log("转向后未看到同类参照，已按灵敏度转动，角度未复核。")
                return True
            runtime.log("无法复核转向，请让地面白线或地砖直边保持可见。")
            return False
        kind, angle = reading
        misses = 0
        error = angle - wanted
        tolerance = 0.10 if kind == "白线" else 1.0
        if abs(error) <= tolerance:
            stable += 1
            if stable == 3:
                if exiting:
                    _save_view(runtime, "final", frame)
                runtime.log(f"转向复核：{kind}偏差 {error:+.3f}°，连续三帧达标。")
                return not stopped()
            runtime.sleep(0.12)
            continue
        stable = 0
        if abs(error) > 25:
            runtime.log("地面参照偏差过大，停止转向。")
            return False
        if last_error is not None:
            response = (last_error - error) / last_dx
            if response <= 0:
                runtime.log("镜头没有向目标方向靠近，停止转向。")
                return False
            gain = min(90.0, max(1.0, 1 / response))
        cap = 32 if last_error is None else 120
        dx = min(cap, max(1, round(abs(error) * gain * 0.85))) * (1 if error > 0 else -1)
        travelled += abs(dx)
        if travelled > 35 * ppd:
            runtime.log("已达到转向微调上限，停止行动。")
            return False
        runtime.log(f"转向微调：{kind}偏差 {error:+.3f}°，移动 {dx:+d} 像素。")
        if not _pan(runtime, dx, stopped):
            return False
        last_error, last_dx = error, dx
        runtime.sleep(0.28)
    runtime.log("转向复核未稳定，停止行动。")
    return False


def turn_from_exit(runtime: Runtime, expired: Callable[[], bool], ppd: float) -> bool:
    if runtime.stopped or expired():
        return False
    runtime.log("米友家装定位：已出门，等待 4 秒后直接向右转身。")
    runtime.sleep(4.0)
    return turn_camera(runtime, 180, expired, ppd, exiting=True)
