"""Horizontal camera alignment to a single stripe, painted T or multi-branch stripe."""
from __future__ import annotations

from collections.abc import Callable
import math
import time
from typing import NamedTuple

import cv2
import numpy as np

from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.frame_cache import FrameCache
from maapetit.agent.img_types import Frame, U8Array
from maapetit.agent.navigation.controller import relative_camera

_MAX_SLOPE_NOISE = 0.10
_FINE_ANGLE = 0.5
_MAX_ANGLE = 22.0
_ROI_TOP = 235


def _branches(mask: U8Array, slope: float, intercept: float, width: float, sign: int) -> list[float]:
    """Look for narrow stems attached to the stripe, with dark gaps between them."""
    h, w = mask.shape
    xs = np.arange(w)
    levels = np.array([0.65, 0.95, 1.25, 1.55, 1.85, 2.15])[:, None]
    ys = np.rint(slope * xs + intercept + sign * levels * width).astype(int)
    ink = ((ys >= 0) & (ys < h) & (mask[ys.clip(0, h - 1), xs] != 0))
    stems = ink[:2].all(axis=0) & (ink.sum(axis=0) >= 5)
    edges = np.diff(np.r_[0, stems, 0].astype(int))
    return [float((a + b) / 2) for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))
            if 0.38 * width <= b - a <= 2.9 * width]


def _fit_stripe(
    mask: U8Array, gray: U8Array, threshold: float, slope: float, intercept: float,
) -> tuple[float, float] | None:
    h, w = mask.shape
    # Sample vertical bright runs, excluding columns where a stem meets the bar.
    xs = np.arange(w)
    ys = np.rint(slope * xs + intercept).astype(int) + np.arange(-36, 37)[:, None]
    ink = (ys >= 0) & (ys < h) & (mask[ys.clip(0, h - 1), xs] != 0)
    changes = np.diff(ink.astype(np.int8), axis=0)
    start, col = np.where(changes == 1)
    if not len(col):
        return None
    ends = np.minimum.accumulate(np.where(changes == -1, np.arange(72)[:, None], 99)[::-1], axis=0)[::-1]
    stop = ends[start, col]
    widths = stop - start
    valid = (stop < 72) & (widths >= 4) & (widths <= 27) & (np.abs((stop + start) / 2 - 36) < 19)
    x = col[valid]
    widths = widths[valid]
    top = ys[start[valid], x]
    bottom = top + widths + 1
    # Interpolate both edge crossings before fitting. At 0.1 degrees the
    # stripe may rise by less than one pixel over its whole visible length.
    inside = (top >= _ROI_TOP) & (bottom < h)
    x, widths = x[inside], widths[inside]
    top, bottom = top[inside], bottom[inside]
    upper = gray[top, x].astype(float)
    lower = gray[bottom, x].astype(float)
    upper_offset = (threshold - upper) / (gray[top + 1, x] - upper)
    lower_offset = (threshold - lower) / (gray[bottom - 1, x] - lower)
    y = (top + bottom + upper_offset - lower_offset) / 2
    for _ in range(3):
        if len(x) < 0.29 * w or np.ptp(x) < 0.43 * w:
            return None
        m, c = np.polyfit(x, y, 1)
        thickness = float(np.median(widths))
        keep = (np.abs(y - (m * x + c)) < max(3.0, thickness * 0.40)) & (np.abs(widths - thickness) < thickness * 0.45)
        x, y, widths = x[keep], y[keep], widths[keep]
    if len(x) < 0.29 * w or np.ptp(x) < 0.43 * w:
        return None
    m, c = np.polyfit(x, y, 1)
    angle = math.degrees(math.atan(m))
    if abs(angle) > _MAX_ANGLE or np.std(y - (m * x + c)) > 0.24 * thickness:
        return None
    # A bright pavement below a curb produces many apparent "stems" at
    # tile seams. Painted stems occupy only a small fraction of the road.
    xs = np.arange(w)
    down = _branches(mask, m, c, thickness, 1)
    up = _branches(mask, m, c, thickness, -1)
    if max(len(down), len(up)) < 2 or len(down) == len(up):
        return None
    sign, stems = (1, down) if len(down) > len(up) else (-1, up)
    side = np.rint(m * xs + c + sign * 1.6 * thickness).astype(int)
    visible = (side >= _ROI_TOP) & (side < h)
    if not visible.any() or mask[side[visible], xs[visible]].mean() > 0.32:
        return None
    attached = []
    for center in stems:
        cx = round(center)
        cy = round(m * center + c)
        if not (0 <= cy < h and mask[cy, cx]):
            continue
        # Each junction must have a fitted bar on both sides. Pavement and
        # vegetation can otherwise create spurious stems along a curb.
        if all(np.count_nonzero(np.abs(x - (cx + side * 2 * thickness)) < thickness) >= 0.6 * thickness
               for side in (-1, 1)):
            attached.append(center)
    if not any(4 * thickness < b - a < 24 * thickness for a, b in zip(attached, attached[1:])):
        return None
    return angle, float(len(x))


class _Mark(NamedTuple):
    angle: float
    length: int
    along: float  # signed distance to the center axis, in the rotated image
    across: float
    vertical: bool
    kind: str


def _add_mark(marks: list[_Mark], mark: _Mark) -> None:
    # Threshold passes can describe the same stroke. Keep its first clean outline.
    if not any(m.vertical == mark.vertical and abs(m.along - mark.along) < 8
               and abs(m.across - mark.across) < 8 for m in marks):
        marks.append(mark)


def _center_angle(marks: list[_Mark]) -> float | None:
    """Estimate inclination at screen center when perspective fans out a row of marks."""
    nearest = min(marks, key=lambda mark: (abs(mark.along), -mark.length))
    opposite = None
    for mark in marks:
        if mark == nearest:
            continue
        delta = abs(mark.angle - nearest.angle)
        if delta > 3:
            return None
        span = mark.along - nearest.along
        slope = math.tan(math.radians((mark.angle + nearest.angle) / 2))
        # Only allow extra angular spread on the same projected road, not
        # unrelated markings at different depths or on perpendicular axes.
        same_row = (
            mark.vertical == nearest.vertical
            and abs(mark.across - nearest.across - span * slope) <= 0.20 * min(mark.length, nearest.length)
            and delta <= 0.35 + 0.0045 * abs(span)
        )
        if not same_row:
            if delta > 1.0:
                return None
            continue
        if mark.along * nearest.along < 0 and (opposite is None or abs(mark.along) < abs(opposite.along)):
            opposite = mark
    if opposite is None or abs(nearest.along) < 0.25 * nearest.length:
        return nearest.angle
    # If the avatar hides the middle T, interpolate between the bracketing
    # marks instead of alternating between left and right on successive frames.
    weight = -nearest.along / (opposite.along - nearest.along)
    return nearest.angle + weight * (opposite.angle - nearest.angle)


def _tee_angles(gray: U8Array) -> list[_Mark]:
    """Find isolated painted Ts by their two concave corners, regardless of orientation."""
    low, high = np.percentile(gray, (35, 99.9))
    if high - low < 25:
        return []
    candidates: list[_Mark] = []
    # Bright HUD text can dominate the global threshold on a dark road.
    # Combine the high-contrast outlines with fainter marks from the local mask.
    contrast = cv2.subtract(gray, cv2.blur(gray, (45, 45)))
    for ratio in (0.62, 0.0, 0.44):
        if ratio:
            mask = (gray >= low + ratio * (high - low)).astype(np.uint8)
        else:
            mask = (contrast >= 21).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            if cv2.contourArea(contour) < 360:
                continue
            points = cv2.approxPolyDP(contour, 2.5, True).reshape(-1, 2).astype(float)
            if len(points) > 8:
                points = cv2.approxPolyDP(contour, 4.5, True).reshape(-1, 2).astype(float)
            if len(points) != 8:
                continue
            # Start at the long uninterrupted back of the T. In contour order
            # the two inside corners must flank the stem (vertices 3 and 6).
            edges = np.roll(points, -1, axis=0) - points
            start = int(np.argmax(np.linalg.norm(edges, axis=1)))
            points = np.roll(points, -start, axis=0)
            edges = np.roll(edges, -start, axis=0)
            length = np.linalg.norm(edges, axis=1)
            if length[0] < 55 or min(length) < 3 or min(length[2], length[6]) < length[0] * 0.14:
                continue
            prev = np.roll(edges, 1, axis=0)
            turns = prev[:, 0] * edges[:, 1] - prev[:, 1] * edges[:, 0]
            if np.flatnonzero(turns > 0).tolist() != [3, 6]:
                continue
            unit = edges / length[:, None]
            # Perspective can shear the entire T. Require both sides of the
            # stem to remain parallel, even when it meets the bar obliquely.
            if unit[3] @ unit[5] > -0.90 or max(abs(unit[0] @ unit[k]) for k in (1, 3, 5, 7)) > 0.80:
                continue
            # The stem tip may be only a few pixels wide. Check the longer arms.
            if min(abs(unit[0] @ unit[k]) for k in (2, 6)) < 0.92:
                continue
            if min(length[3], length[5]) < max(length[1], length[7]):
                continue
            # Rotate the coordinate system, never the camera, to make the
            # back edge run left-to-right. The signed angular error is unchanged.
            dx, dy = edges[0]
            vertical = abs(dy) > abs(dx)
            plane = np.rot90(gray) if vertical else gray
            x, y = points[:2].T
            if vertical:
                x, y = y, gray.shape[1] - 1 - x
            m = float((y[1] - y[0]) / (x[1] - x[0]))
            if abs(m) > 0.84:
                continue
            xs = np.arange(int(min(x)) + 5, int(max(x)) - 4)
            ys = np.rint(m * (xs - x[0]) + y[0]).astype(int)
            if ys.min() < 4 or ys.max() + 4 >= plane.shape[0]:
                continue
            # A short bar may rise by less than one pixel. Use the centroid of
            # its brightness gradient instead of rounding the two endpoints.
            rows = ys + np.arange(-4, 5)[:, None]
            gradient = np.diff(plane[rows, xs].astype(float), axis=0)
            weights = np.maximum(0, gradient * np.sign(x[0] - x[1]))
            strength = weights.sum(axis=0)
            keep = strength > (0.4 * (high - low) if ratio else 25)
            if keep.sum() < 0.8 * len(xs):
                continue
            centers = ((rows[:-1] + 0.5) * weights).sum(axis=0)[keep] / strength[keep]
            slope, offset = np.polyfit(xs[keep], centers, 1)
            if np.std(centers - slope * xs[keep] - offset) < 0.8:
                mid = float(x.mean())
                _add_mark(candidates, _Mark(
                    math.degrees(math.atan(slope)), int(keep.sum()),
                    mid - plane.shape[1] / 2, float(slope * mid + offset), vertical, "T形",
                ))
    return candidates


def _bar_angles(gray: U8Array, frame: Frame) -> list[_Mark]:
    """Locate isolated, finite stripes. Fit the two long edges at capture resolution."""
    h, w = gray.shape
    low, high = np.percentile(gray, (35, 99.9))
    if high - low < 25:
        return []
    source = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    candidates: list[_Mark] = []
    for ratio in (0.60, 0.42):
        mask = (gray >= low + ratio * (high - low)).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            # Require both end caps and keep away from HUD labels and frame edges.
            if min(x, y, w - x - width, h - y - height) < 5 or max(width, height) < 38:
                continue
            if not (0.15 * w < x + width / 2 < 0.85 * w and 0.23 * h < y + height / 2 < 0.93 * h):
                continue
            rect = cv2.minAreaRect(contour)
            if cv2.contourArea(contour) < 0.74 * rect[1][0] * rect[1][1]:
                continue
            quad = cv2.approxPolyDP(cv2.convexHull(contour), 1.8, True)
            if len(quad) != 4:
                quad = cv2.boxPoints(rect)
            if not cv2.isContourConvex(quad):
                continue
            points = quad.reshape(4, 2).astype(float)
            lengths = np.linalg.norm(np.roll(points, -1, axis=0) - points, axis=1)
            start = int(np.argmax(lengths))
            length, end1, opposite, end2 = np.roll(lengths, -start)
            if (length < 40 or opposite < 0.8 * length or min(end1, end2) < 3
                    or max(end1, end2) > min(32, length / 3) or max(end1, end2) > 1.7 * min(end1, end2)):
                continue
            points = np.roll(points, -start, axis=0)
            dx, dy = points[1] - points[0]
            if min(abs(dx), abs(dy)) > 0.84 * max(abs(dx), abs(dy)):
                continue
            plane = source
            points = (points + 0.5) * [source.shape[1] / w, source.shape[0] / h] - 0.5
            if abs(dy) > abs(dx):
                plane = np.rot90(source)
                points = np.column_stack((points[:, 1], source.shape[1] - 1 - points[:, 0]))
            # Both long sides must span nearly the same interval. Exclude rounded ends.
            p, q = np.sort(points[:2, 0]), np.sort(points[2:, 0])
            margin = max(3, round(0.055 * (p[1] - p[0])))
            xs = np.arange(math.ceil(max(p[0], q[0])) + margin, math.floor(min(p[1], q[1])) - margin + 1)
            if len(xs) < 30 or len(xs) < 0.70 * (p[1] - p[0]):
                continue
            edges = []
            for side in (points[:2], points[2:]):
                ordered = side[np.argsort(side[:, 0])]
                edges.append(np.interp(xs, ordered[:, 0], ordered[:, 1]))
            top, bottom = sorted(edges, key=lambda edge: float(edge.mean()))
            radius = min(round(3 * source.shape[0] / h), int(np.min(bottom - top) * 0.48))
            if radius < 2 or top.min() < radius or bottom.max() >= plane.shape[0] - radius - 1:
                continue
            # Gradient centroids preserve fractional pixel coverage. Averaging the two
            # boundaries cancels perspective taper and opposite edge threshold biases.
            good = np.ones(len(xs), dtype=bool)
            center = np.zeros(len(xs))
            for edge, sign in ((top, 1), (bottom, -1)):
                rows = np.rint(edge).astype(int) + np.arange(-radius, radius + 1)[:, None]
                values = plane[rows, xs].astype(float)
                good &= sign * (values[-1] - values[0]) >= max(22, 0.32 * (high - low))
                weights = np.maximum(sign * np.diff(values, axis=0), 0)
                center += 0.5 * ((rows[:-1] + 0.5) * weights).sum(axis=0) / np.maximum(weights.sum(axis=0), 1)
            if good.sum() < 0.87 * len(xs):
                continue
            slope, offset = np.polyfit(xs[good], center[good], 1)
            residual = center[good] - slope * xs[good] - offset
            # On a short line, even a small amount of edge noise can dominate
            # the requested tolerance. Avoid certifying a noisy near-zero slope.
            scatter = float(np.std(residual))
            angle = math.degrees(math.atan(slope))
            spread = float(np.linalg.norm(xs[good] - xs[good].mean()))
            if scatter > 0.38 or (abs(angle) <= _FINE_ANGLE and math.degrees(scatter / spread) > _MAX_SLOPE_NOISE):
                continue
            mid = float(xs.mean())
            scale = h / source.shape[0]
            _add_mark(candidates, _Mark(
                angle, round(good.sum() * scale), (mid - plane.shape[1] / 2) * scale,
                float(slope * mid + offset) * scale, bool(abs(dy) > abs(dx)), "直线",
            ))
    return candidates


# Even when no callback was supplied, keep the conflict reason. Exit turns
# must distinguish "no stripe" from "conflicting stripes" before trying tiles.
_STRIPE_READINGS = FrameCache[tuple[float | None, str]](capacity=3)


def stripe_angle(frame: Frame, report: Callable[[str], None] | None = None) -> float | None:
    """Signed image angle, not an estimate of absolute world heading."""
    if frame is None or frame.size == 0 or frame.ndim != 3:
        return None
    angle, message = _STRIPE_READINGS.get_or_compute(frame, (), lambda: _read_stripe(frame))
    if report and message:
        report(message)
    return angle


def _read_stripe(frame: Frame) -> tuple[float | None, str]:
    h, w = frame.shape[:2]
    view = cv2.resize(frame, (round(w * 540 / h), 540), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY).astype(np.uint8, copy=False)
    # A vertical stripe at 92 degrees needs the same correction as a horizontal
    # one at 2 degrees. Compare signed offsets, never raw compass bearings.
    marks = _tee_angles(gray) + _bar_angles(gray, frame)
    readings: list[tuple[float, int]] = []
    details = []
    conflict = False
    for vertical, label in ((False, "横"), (True, "竖")):
        group = [mark for mark in marks if mark.vertical == vertical]
        if not group:
            continue
        details.extend(f"{label}{mark.kind} {mark.angle:+.2f}°" for mark in group)
        angle = _center_angle(group)
        if angle is None:
            conflict = True
        else:
            readings.append((angle, max(mark.length for mark in group)))

    for turns in (0, 1, 3, 2):
        rotated = np.rot90(gray, turns)
        vertical = turns % 2 == 1
        ladders = _ladder_angles(rotated, vertical=vertical)
        # Outside the original road region, require a continuous majority.
        if turns:
            ladders = [item for item in ladders if item[1] >= 0.5 * rotated.shape[1]]
        if not ladders:
            continue
        if np.ptp([item[0] for item in ladders]) > 1.0:
            conflict = True
        angle, support = max(ladders, key=lambda item: item[1])
        readings.append((angle, int(support)))
        details.append(f"{'竖' if vertical else '横'}分支线 {angle:+.2f}°")

    if not details:
        return None, ""
    if conflict or np.ptp([item[0] for item in readings]) > 1.0:
        return None, "白线方向冲突：" + "，".join(details)
    angle = max(readings, key=lambda item: item[1])[0]
    return angle, "白线识别：" + "，".join(details) + f"；采用 {angle:+.3f}°。"


def _ladder_angles(gray: U8Array, *, vertical: bool = False) -> list[tuple[float, float]]:
    h, w = gray.shape
    if h <= 300:
        return []
    # The T markings may be blue under night lighting. Compare brightness
    # relative to the road instead of requiring neutral, pure white pixels.
    low, high = np.percentile(gray[300:], (35, 99 if vertical else 97))
    candidates: list[tuple[float, float]] = []
    if high - low < 25:
        return candidates
    for ratio in (0.58, 0.43):
        threshold = float(low + ratio * (high - low))
        mask = (gray >= threshold).astype(np.uint8)
        mask[:_ROI_TOP] = 0
        edges = cv2.Canny(mask * 255, 40, 100)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 720, 55, minLineLength=0.19 * w, maxLineGap=28)
        if lines is None:
            continue
        seen: list[tuple[float, float]] = []
        for x1, y1, x2, y2 in sorted(lines[:, 0], key=lambda line: -abs(int(line[2]) - int(line[0]))):
            if abs(x2 - x1) < w * 0.18:
                continue
            slope = float(y2 - y1) / float(x2 - x1)
            mid = y1 + slope * (w / 2 - x1)
            if not (270 < mid < h - 24) or abs(slope) > 0.42:
                continue
            if any(abs(mid - y) < 9 and abs(slope - m) < 0.018 for y, m in seen):
                continue
            seen.append((mid, slope))
            result = _fit_stripe(mask, gray, threshold, slope, y1 - slope * x1)
            if result:
                candidates.append(result)
            if len(seen) >= 8:
                break
        if candidates:
            break
    return candidates


def align_white_line(runtime: Runtime, expired: Callable[[], bool], *, tolerance: float = 0.05) -> bool:
    """Probe horizontal sensitivity, settle and remeasure after every adjustment."""
    deadline = time.monotonic() + (16 if tolerance < 0.05 else 12)
    runtime.log(f"白线校准：目标 ±{tolerance:.2f}°，连续 3 帧达标。")
    stable = misses = moves = stalled = reversals = 0
    previous: float | None = None
    last_dx = 0
    gain = 6.0
    diagnostics: list[str] = []
    while not runtime.stopped and not expired() and time.monotonic() < deadline:
        diagnostics.clear()
        angle = stripe_angle(runtime.capture(), diagnostics.append)
        if diagnostics and (angle is None or (not moves and not stable) or misses):
            runtime.log(diagnostics[0])
        if runtime.stopped or expired() or time.monotonic() >= deadline:
            break
        if angle is None:
            stable = 0
            misses += 1
            if misses >= 3:
                if diagnostics:
                    runtime.log("白线校准失败：白线方向冲突，请让目标标记单独可见。")
                else:
                    runtime.log("白线校准失败：请完整露出一条白色直线或 T 形，靠近画面中央，大致水平或垂直。")
                return False
            runtime.sleep(0.15)
            continue
        misses = 0
        if abs(angle) <= tolerance:
            stable += 1
            if stable >= 3:
                runtime.log(f"白线校准完成：画面倾角 {angle:+.3f}°，连续 3 帧在 ±{tolerance:.2f}° 内。")
                return True
            runtime.sleep(0.12)
            continue
        stable = 0
        if moves >= (14 if tolerance < 0.05 else 10):
            break
        if previous is not None:
            response = (previous - angle) * (1 if last_dx > 0 else -1)
            if response < -0.55:
                runtime.log("白线校准失败：镜头响应方向异常，请检查是否反转视角或手动移动了鼠标。")
                return False
            # A single mouse count can move the stripe by only 0.03 degrees.
            # Keep the coarse stall guard but resolve smaller changes near zero.
            min_response = 0.012 if abs(previous) <= _FINE_ANGLE else 0.12
            stalled = stalled + 1 if response < min_response else 0
            if stalled >= 2:
                runtime.log("白线校准失败：镜头未响应，请检查游戏焦点及鼠标状态。")
                return False
            if previous * angle < 0 and abs(last_dx) == 1:
                reversals += 1
                if reversals >= 2:
                    runtime.log("白线校准失败：单步微调反复跨过目标，请降低游戏视角灵敏度。")
                    return False
            else:
                reversals = 0
            if response >= min_response:
                gain = min(90.0, max(1.0, abs(last_dx) / response))
        cap = 24 if not moves else 120
        if abs(angle) <= _FINE_ANGLE:
            cap = 1 if not moves or abs(angle) <= 0.10 else 6
        # After a clear response, finish a nearby whole-count correction
        # directly. Splitting it can land on opposite sides of a pixel edge.
        counts = abs(angle) * gain
        direct = previous is not None and abs(last_dx) >= 4 and counts <= 10 and abs(counts - round(counts)) < 0.10
        dx = max(1, min(cap, round(counts if direct else counts * 0.80))) * (1 if angle > 0 else -1)
        runtime.log(f"白线校准：画面倾角 {angle:+.3f}°，水平微调 {dx:+d}。")
        if runtime.stopped or expired() or not relative_camera(runtime.controller, dx, 0, humanize=False):
            return False
        previous, last_dx = angle, dx
        moves += 1
        runtime.sleep(0.28)
    if not runtime.stopped:
        runtime.log("白线校准失败：未在限定次数或时间内对正。")
    return False
