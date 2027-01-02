"""Select a tool by the icon inside a detected radial-menu button."""
from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.img_types import Frame

# 14x14 ink density signatures from the 2560px wheel, one hex digit per block.
# The central 70% of each button excludes its rim, selection tick and caption.
_GLYPHS = {
    "hand": (
        "0000000000000000000000000000000000000000000001100000000000043323333310"
        "0003001000004003444400000022122010300000120300100000004002300000003310"
        "00133333330000000000000000000000000000000000000000000000"
    ),
    "rod": (
        "0000000000000000010000000000002b10000010000060000355452000732553176310"
        "000230069400000000018b10000000000ca000000000005c200000000003f500000000"
        "000ae100000000000ea0000000000007300000000000000000000000"
    ),
    "net": (
        "000000000000000000000000000000005acb7000000008affff30000000de8ee500000"
        "0005ff9600000000316eb4000000007e127910000000691006d10000000000008d1000"
        "0000000008d10000000000007d100000000000030000000000000000"
    ),
    "tongs": (
        "0000000000000000000449300000000007a97000000095bfff900000006e9efa100000"
        "03c5f61d20000000005f4f7000000000058f8100000000004f8c10000000006f5c9100"
        "0000002c32a900000000088031000000000580000000000000000000"
    ),
    "axe": (
        "30000000000000630000000000004300003800000093008af80000003106ffd1000000"
        "02dffe7500000003fff9af70000000bff91df70000001cfe22df700000018d402df700"
        "0000000001bf70000000000004200000000000000000000000000000"
    ),
    "shovel": (
        "0000000000000000000000067000000000001b6700000000001ec300000000008c0000"
        "00000032e60000000006ffb0000000011efff5000000085fffe20000003a5ffc830000"
        "00af6ab86d0000002bffffc400000000022100000000000000000001"
    ),
    "water": (
        "000000000000000000000000000000000000000000000000000000212b83a0000006fa"
        "5ff7503414bd82057c3cffff91001d24ffffb80000000cfffaa400000007ca7bd00000"
        "00018dfc200000000003200000000000000000000000000000000000"
    ),
    "roller": (
        "00000000000000000000031000000000008fa91000000009fff7b0000001bfffc8b000"
        "001cfffa9a0000009fff9a800000003eff2c4000000004b2019400000003e1004fa000"
        "0002d1000bf8000000000002b5000000000000000000000000000000"
    ),
}
_TEMPLATES = {
    name: np.array([int(c, 16) / 15 for c in data], np.float32).reshape(14, 14)
    for name, data in _GLYPHS.items()
}
TOOLS = tuple(_TEMPLATES)


def _glyph(crop: Frame) -> str | None:
    # The template averages 4x4 pixel cells. A thin outline such as the hand
    # can straddle two cells after downsampling. Also try a half-cell offset
    # along each axis, comparing every tool with the same ambiguity margin.
    ink = np.clip((210.0 - crop.astype(np.float32)) / 85, 0, 1)
    samples = [
        cv2.resize(ink[y:y + 72, x:x + 72], (18, 18), interpolation=cv2.INTER_AREA)
        for x, y in ((0, 0), (0, 2), (2, 0), (2, 2))
    ]
    scores = []
    for name, template in _TEMPLATES.items():
        score = max(float(cv2.matchTemplate(sample, template, cv2.TM_CCOEFF_NORMED).max()) for sample in samples)
        scores.append((score, name))
    scores.sort(reverse=True)
    best, name = scores[0]
    return name if best >= 0.61 and best - scores[1][0] >= 0.06 else None


def wheel_slots(frame: Frame, sx: float, sy: float) -> dict[str, tuple[int, int]]:
    """Find cream/gold buttons around the player, rejecting empty or ambiguous slots."""
    if frame is None or not frame.size:
        return {}
    h, w = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # Normalize around the screen centre, including the 16:10 vertical squeeze.
    transform = np.array([[sx, 0, w / 2 - 270 * sx], [0, sy, h / 2 - 265 * sy]], dtype=np.float32)
    view = cv2.warpAffine(gray, transform, (540, 530), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    circles = cv2.HoughCircles(cv2.GaussianBlur(view, (5, 5), 1.4), cv2.HOUGH_GRADIENT,
                               1.2, 58, param1=70, param2=36, minRadius=33, maxRadius=47)
    if circles is None:
        return {}
    found: dict[str, tuple[int, int]] = {}
    duplicate: set[str] = set()
    for x, y, _ in np.rint(circles[0]).astype(int):
        if not 132 <= np.hypot(x-270, y-265) <= 205:
            continue
        crop = view[y - 36:y + 38, x - 36:x + 38]
        if np.median(crop[10:62, 10:62]) < 205:
            continue
        key = _glyph(crop)
        if key is None:
            continue
        if key in found:
            duplicate.add(key)
        found[key] = (round(w/2 + (int(x)-270)*sx), round(h/2 + (int(y)-265)*sy))
    for key in duplicate:
        found.pop(key, None)
    return found if len(found) >= 2 else {}


def switch_tool(runtime: Runtime, name: str, expired: Callable[[], bool]) -> bool:
    def stopped() -> bool:
        return runtime.stopped or expired()

    def read() -> dict[str, tuple[int, int]]:
        frame = runtime.capture()
        return wheel_slots(frame, runtime.capture_horizontal_scale, runtime.capture_vertical_scale)

    def find_slots() -> dict[str, tuple[int, int]]:
        slots = {}
        for attempt in range(5):
            if stopped():
                break
            slots = read()
            if name in slots or attempt == 4:
                break
            runtime.sleep(0.15)
        return slots

    def hover(slots: dict[str, tuple[int, int]]) -> bool:
        if name not in slots:
            runtime.log("切换工具失败：未在工具环中确认目标图标。")
            return False
        if stopped() or not runtime.move(*slots[name]):
            return False
        runtime.sleep(0.12)
        return not stopped()

    if name not in TOOLS or stopped() or not runtime.press_key("tool_ring", post_delay=0.32):
        return False
    slots = find_slots()
    if stopped():
        return False
    if slots:
        selected = hover(slots) and runtime.click(*slots[name], post_delay=0.5)
    else:
        # In hold mode releasing Tab selects the hovered slot. Never click the world.
        with runtime.pressed_keys(["tool_ring"]):
            runtime.sleep(0.32)
            slots = find_slots()
            selected = not stopped() and hover(slots)
        if stopped() or not slots:
            return False
        runtime.sleep(0.5)
    if stopped():
        return False
    if read():
        if not stopped():
            runtime.press_key("tool_ring", post_delay=0.2)
        if selected:
            runtime.log("选择后工具环仍未关闭，停止行动。")
        return False
    return selected and not stopped()
