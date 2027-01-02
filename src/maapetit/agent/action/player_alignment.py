"""Refine a rear view by comparing bilateral detail on a stationary character."""
from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

from maapetit.agent.action.inland.calibration import _load_saved_yaw_px_per_deg
from maapetit.agent.action.inland.settings import STEER_REF_PX_PER_DEG
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.controller import relative_camera


def back_score(frame: Frame) -> float:
    """Measure reflected edge agreement across the upper body, excluding HUD and feet."""
    if frame.size == 0:
        return 0.0
    h, w = frame.shape[:2]
    roi = frame[round(h * 0.39):round(h * 0.61), round(w * 0.46):round(w * 0.54)]
    if roi.size == 0:
        return 0.0
    patch = cv2.resize(roi, (102, 158), interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), (9, 9), 2.1)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0).clip(-90, 90)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1).clip(-90, 90)
    best = 0.0
    # Different idle poses shift the torso slightly. Require support across several
    # bands so one symmetric hat, road stripe or chair edge cannot dominate.
    for x in range(46, 57):
        left = slice(x - 26, x - 3)
        right = slice(x + 25, x + 2, -1)
        a, b = gx[:, left], gx[:, right]
        c, d = gy[:, left], gy[:, right]
        energy = a * a + b * b + c * c + d * d
        pair = 2 * (c * d - a * b)
        scores = []
        for y in range(0, 150, 30):
            band = slice(y, y + 30)
            scores.append(float(pair[band].sum()) / max(1e5, float(energy[band].sum())))
        # Prefer the optical center over a partial match on one side of the body.
        best = max(best, float(np.mean(sorted(scores)[1:4])) - 0.016 * abs(x - 51))
    return best


def align_player(runtime: Runtime, expired: Callable[[], bool], *, step: int = 2) -> bool:
    """Search a limited arc behind the character and verify the best view twice."""
    def cancelled() -> bool:
        return runtime.stopped or expired()

    if cancelled() or not runtime.ui.is_main_hud(runtime.capture()):
        return False
    ppd = _load_saved_yaw_px_per_deg() or STEER_REF_PX_PER_DEG
    sent = 0

    def aim(angle: float) -> bool:
        nonlocal sent
        target = round(angle * ppd)
        while target != sent:
            limit = max(1, round(10 * ppd))
            dx = max(-limit, min(limit, target - sent))
            if cancelled() or not relative_camera(runtime.controller, dx, 0, humanize=False):
                return False
            sent += dx
            runtime.sleep(0.18)
        return not cancelled()

    def fail(reason: str) -> bool:
        if not cancelled():
            runtime.log(f"人物朝向校准停止：{reason}，尝试还原镜头。")
            aim(0)
        return False

    # Reflections alone cannot distinguish a face from a back. Never search a full turn.
    samples: dict[int, float] = {}
    coarse = 8 if step == 4 else 6
    for angle in (0, *range(-coarse, -25, -coarse), *range(coarse, 25, coarse)):
        if not aim(angle):
            return False
        samples[angle] = back_score(runtime.capture())
    best = max(samples, key=samples.__getitem__)
    peak = samples[best]
    runtime.log(f"人物朝向校准：粗测 {best:+d}°，背影对称度 {peak:.2f}。")
    if abs(best) == 24 or peak < 0.30:
        return fail("请让人物保持静止，并将镜头移至背后附近")
    if any(score > peak - 0.055 for angle, score in samples.items() if abs(angle - best) >= 12):
        return fail("多个角度相似，无法确定人物朝向")
    for delta in range(coarse - step, -coarse, -step):
        if not delta:
            continue
        if not aim(best + delta):
            return False
        samples[best + delta] = back_score(runtime.capture())
    chosen = max(samples, key=samples.__getitem__)
    if not aim(chosen):
        return False
    for _ in range(2):
        runtime.sleep(0.15)
        if cancelled():
            return False
        frame = runtime.capture()
        if not runtime.ui.is_main_hud(frame):
            return False
        if back_score(frame) < max(0.30, samples[chosen] - 0.08):
            return fail("背影复测不稳定")
    runtime.log(f"人物朝向校准完成：搜索步长 {step}°，水平调整约 {chosen:+d}°。")
    return not cancelled()
