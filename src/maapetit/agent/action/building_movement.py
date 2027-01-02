"""Door prompts and phone travel for configured movement sequences."""
from __future__ import annotations

import re
from collections.abc import Callable
from time import monotonic

import cv2
import numpy as np

from maapetit.agent.daily.catalog import KNOWN_RESIDENT_NAMES, PHONE_APPS, resident_name_candidates
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.game_view import horizontal_scale_of, panel_point, panel_roi
from maapetit.agent.img_types import Frame, MaskBool
from maapetit.agent.local_ocr import read_line_label
from maapetit.agent.zh_text import normalize_zh_ocr

_DOORS = {
    "enter_building": re.compile(r"(?:进门|进屋|进入(?:建筑物?|房间|房屋|屋内|室内|[一-鿿]{1,12}的家)?)"),
    "exit_building": re.compile(r"(?:出门|出去|出屋|离开(?:建筑物?|房间|房屋|屋内|室内|[一-鿿]{1,12}的家)?)"),
}


def _loaded(runtime: Runtime, expired: Callable[[], bool]) -> bool:
    # Require a transition, then two consecutive world frames before resuming a route.
    deadline = monotonic() + 25
    left = False
    stable = 0
    while monotonic() < deadline and not expired() and not runtime.stopped:
        if not runtime.ui.is_main_hud(runtime.capture()):
            left = True
            stable = 0
        elif left:
            stable += 1
            if stable == 2:
                return True
        runtime.sleep(0.3)
    runtime.log("没有确认场景切换完成，停止后续移动。")
    return False


def _door_prompt(runtime: Runtime, frame: Frame, direction: str) -> bool:
    prompts = [
        key for hit in runtime.ocr(frame=frame, roi=(580, 100, 700, 550)) if hit.center[0] >= 600
        for key, pattern in _DOORS.items()
        if pattern.fullmatch(re.sub(r"^(?:F|【F】|\[F\])?", "", "".join(normalize_zh_ocr(hit.text).split())))
    ]
    return prompts == [direction]


def use_door(runtime: Runtime, direction: str, expired: Callable[[], bool]) -> bool:
    frame = runtime.capture()
    if not runtime.ui.is_main_hud(frame):
        runtime.log("进出建筑需要先回到游戏主界面。")
        return False
    if not _door_prompt(runtime, frame, direction):
        runtime.log("请站在门前，确保画面显示对应的进入或离开提示。")
        return False
    if expired() or runtime.stopped or not runtime.press_key("interact", post_delay=0.1):
        return False
    return _loaded(runtime, expired)


# Normalized 1280x720 capture coordinates. The top-left heading is the only
# name in this UI. Portrait positions can move when the list is scrolled.
_APP = PHONE_APPS["homi_decor"]
_PORTRAITS: dict[str, Frame] = {}


def _spans(mask: MaskBool) -> list[tuple[int, int]]:
    changes = np.diff(np.r_[False, mask, False].astype(np.int8))
    return [(int(a), int(b)) for a, b in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1))]


def _text(value: str) -> str:
    return "".join(normalize_zh_ocr(value).split())


def _bright_label(image: Frame) -> str:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    x, y, w, h = cv2.boundingRect((gray > 165).astype(np.uint8))
    if w < 12 or h < 7:
        return ""
    return _text(read_line_label(gray[max(0, y - 2):y + h + 2, max(0, x - 3):x + w + 3]))


def _panel_view(runtime: Runtime, frame: Frame) -> Frame:
    """Restore the centered 16:9 panel before examining labels and portrait rows.

    On ultrawide, only this band contains the phone / decor panel. Keep the
    original vertical coordinates, including the 16:10 header offset.
    """
    left, _, width, _ = panel_roi((0, 0, 1280, 720), horizontal_scale_of(runtime))
    if width == 1280:
        return frame
    return cv2.resize(frame[:, left:left + width], (1280, 720), interpolation=cv2.INTER_LINEAR)


def _phone_icon(runtime: Runtime, frame: Frame) -> tuple[int, int] | None:
    # OCR the app grid only, excluding the phone account header and bottom dock.
    for hit in runtime.ocr(frame=frame, roi=(95, 140, 416, 439), anchor="natural"):
        x, y = hit.center
        if 108 < x < 498 and 192 < y < 570 and _text(hit.text) in _APP:
            return x, y - 30
    # Small captions are sometimes skipped by the text detector. Read just
    # the four columns' dark caption rows using the bundled recognition model.
    for x in (161, 254, 347, 440):
        gray = cv2.cvtColor(frame[:, x - 41:x + 41], cv2.COLOR_BGR2GRAY)
        for y, end in _spans((gray < 128).sum(axis=1) > 8):
            if not (192 < y < 562 and 8 <= end - y <= 18):
                continue
            left, _, width, _ = cv2.boundingRect((gray[y:end] < 128).astype(np.uint8))
            if 42 <= width <= 68:
                label = read_line_label(gray[y - 2:end + 2, max(0, left - 3):left + width + 3])
                if _text(label) in _APP:
                    return x, (y + end) // 2 - 30
    return None


def _portraits(frame: Frame) -> list[int]:
    # Estimate the sidebar color in its empty left margin. Segment rows, not
    # grid slots: a partial first or last icon must never be clicked.
    background = np.median(frame[100:600, 8:23, :3], axis=(0, 1))
    strip = frame[:, 32:115, :3].astype(np.int16)
    content = (np.max(np.abs(strip - background), axis=2) > 28).sum(axis=1) > 18
    return [(start + end) // 2 for start, end in _spans(content)
            if start >= 70 and end < 715 and 57 <= end - start <= 94]


def _selected(frame: Frame, y: int) -> bool:
    # The selected icon has a gold ring outside its dark circular background.
    border = frame[y - 17:y + 18, 28:40]
    return cv2.countNonZero(cv2.inRange(border, np.array([20, 155, 200]), np.array([150, 245, 255]))) >= 45


def _heading(runtime: Runtime, frame: Frame, aliases: tuple[str, ...] = ()) -> tuple[bool, str]:
    for top, middle, bottom in ((12, 38, 64), (46, 70, 94)):
        if _bright_label(frame[top:middle, 82:163]) in _APP:
            name = _bright_label(frame[middle:bottom, 82:201])
            if name in KNOWN_RESIDENT_NAMES or name in aliases:
                return True, name
    hits = runtime.ocr(frame=frame, roi=(65, 4, 150, 110), anchor="natural")
    labels = [_text(hit.text) for hit in hits]
    if not any(label in _APP for label in labels):
        return False, ""
    return True, next((name for name in labels if name in KNOWN_RESIDENT_NAMES or name in aliases), "")


def _visit_button(runtime: Runtime, frame: Frame) -> tuple[int, int] | None:
    # The gift and pin controls immediately to the left are outside this ROI.
    for hit in runtime.ocr(frame=frame, roi=(1040, 590, 235, 130), anchor="natural"):
        x, y = hit.center
        if 1070 <= x <= 1240 and 605 <= y <= 710 and _text(hit.text) == "前往友邻家":
            return x, y
    gray = cv2.cvtColor(frame[:, 1090:1104], cv2.COLOR_BGR2GRAY)
    for top, end in _spans((gray < 112).sum(axis=1) >= 10):
        if 570 <= top and 34 <= end - top <= 62:
            if _bright_label(frame[top + 3:end - 3, 1090:1220]) == "前往友邻家":
                return 1155, (top + end) // 2
    return None


def _scroll_down(runtime: Runtime, x: int, expired: Callable[[], bool]) -> bool:
    if expired() or runtime.stopped:
        return False
    x, _ = panel_point(runtime, x, 360)
    if runtime.scroll_in_place(x, 360, dy=-120, steps=2):
        runtime.sleep(0.55)
        return not (runtime.stopped or expired())
    if expired() or runtime.stopped or not runtime.move(x, 360):
        return False
    runtime.sleep(0.1)
    return not (expired() or runtime.stopped) and runtime.scroll(
        x, 360, dy=-120, steps=2, step_interval=0.12, post_delay=0.55,
    )


def _open_decor(runtime: Runtime, expired: Callable[[], bool]) -> bool:
    if runtime.ui.is_phone_open():
        runtime.log("手机已打开，直接查找米友家装。")
    else:
        runtime.log("准备按手机快捷键打开手机。")
        if expired() or runtime.stopped or not runtime.press_key("phone", post_delay=0.8):
            return False
    previous = None
    unchanged = 0
    for page in range(6):
        for attempt in range(5):
            if attempt:
                runtime.sleep(0.25)
            if runtime.stopped or expired():
                return False
            frame = runtime.capture()
            if runtime.ui.is_phone_open(frame):
                break
        else:
            runtime.log("未确认手机界面，停止查找米友家装。")
            return False
        frame = _panel_view(runtime, frame)
        grid = frame[175:555, 130:485]
        if previous is not None:
            change = _distance(previous, grid)
            runtime.log(f"手机列表第 {page} 次下滚，画面平均变化 {change:.2f}。")
            unchanged = unchanged + 1 if change < 1.0 else 0
        icon = _phone_icon(runtime, frame)
        if icon:
            runtime.log("已在手机中找到米友家装。")
            return not (runtime.stopped or expired()) and runtime.click(*panel_point(runtime, *icon), post_delay=1.0)
        if unchanged >= 2:
            runtime.log("手机已打开，但连续两次下滚后应用列表没有变化，未找到米友家装。")
            return False
        previous = grid.copy()
        if page == 5 or not _scroll_down(runtime, 295, expired):
            break
    runtime.log("手机应用列表中未找到米友家装。")
    return False


def _portrait(frame: Frame, y: int) -> Frame:
    return cv2.resize(frame[y - 24:y + 24, 50:98], (16, 16), interpolation=cv2.INTER_AREA)


def _distance(first: Frame, second: Frame) -> float:
    return float(cv2.absdiff(first, second).mean())


def _ordered_portraits(frame: Frame, aliases: tuple[str, ...], current: str) -> list[tuple[int, Frame]]:
    # Use a signature for ordering and deduplication only. Confirm the name after clicking.
    rows = [(y, _portrait(frame, y)) for y in _portraits(frame)]
    known = next((_PORTRAITS[name] for name in aliases if name in _PORTRAITS), None)
    if known is not None:
        rows.sort(key=lambda row: _distance(row[1], known))
    elif current in aliases:
        rows.sort(key=lambda row: not _selected(frame, row[0]))
    return rows


def _select_portrait(
    runtime: Runtime, y: int, expired: Callable[[], bool], aliases: tuple[str, ...]
) -> tuple[str, Frame] | None:
    """An unreadable name skips this row. Losing the selection stops the search."""
    if runtime.stopped or expired() or not runtime.click(*panel_point(runtime, 73, y), post_delay=0.45):
        return None
    for _ in range(3):
        if runtime.stopped or expired():
            return None
        active = _panel_view(runtime, runtime.capture())
        opened, name = _heading(runtime, active, aliases)
        selected = opened and _selected(active, y)
        if selected and name:
            return name, active
        runtime.sleep(0.22)
    if runtime.stopped or expired():
        return None
    if selected:
        runtime.log("当前头像名字未读清，跳过此头像。")
        return "", active
    runtime.log("点击头像后未能确认选中状态，停止传送。")
    return None


def _visit_selected(runtime: Runtime, name: str, active: Frame, expired: Callable[[], bool]) -> bool:
    button = _visit_button(runtime, active)
    if runtime.stopped or expired():
        return False
    if not button:
        runtime.log(f"已选中{name}，右下角未确认「前往友邻家」，退出家装。")
        runtime.press_key("menu", post_delay=0.5)
        return False
    runtime.log(f"前往友邻家：{name}。")
    return runtime.click(*panel_point(runtime, *button), post_delay=0.1) and _loaded(runtime, expired)


def travel_to_room(runtime: Runtime, target: str, expired: Callable[[], bool]) -> bool:
    if runtime.stopped or expired() or not _open_decor(runtime, expired):
        return False
    aliases = resident_name_candidates(target)
    seen: list[Frame] = []
    unchanged = 0
    for page in range(14):
        if runtime.stopped or expired():
            return False
        frame = _panel_view(runtime, runtime.capture())
        opened, current = _heading(runtime, frame, aliases)
        if not opened:
            runtime.log("未确认米友家装页面，停止传送。")
            return False
        rows = _ordered_portraits(frame, aliases, current)
        if not rows:
            runtime.log("未识别到左侧友邻头像，停止传送。")
            return False
        found_new = False
        for y, signature in rows:
            if any(_distance(signature, old) < 8 for old in seen):
                continue
            found_new = True
            selected = _select_portrait(runtime, y, expired, aliases)
            if selected is None:
                return False
            seen.append(signature)
            name, active = selected
            if not name:
                continue
            _PORTRAITS[name] = signature
            if target == "any" or name in aliases:
                return _visit_selected(runtime, name, active, expired)
        # A small wheel displacement may leave only previously seen complete
        # portraits and a clipped next one. Give it one more turn in that case.
        unchanged = 0 if found_new else unchanged + 1
        if unchanged >= 2 or page == 13 or not _scroll_down(runtime, 73, expired):
            break
    runtime.log(f"已查找左侧头像，未找到指定友邻「{target}」，停止传送。")
    return False


def back_out_of_room(runtime: Runtime, expired: Callable[[], bool]) -> bool:
    """Back up only until the exit becomes available. Release S before interacting."""
    if runtime.stopped or expired():
        return False
    if not _door_prompt(runtime, runtime.capture(), "exit_building"):
        if runtime.stopped or expired():
            return False
        runtime.log("米友家装定位：已进入友邻家，后退寻找出门提示。")
        deadline = monotonic() + 10.0
        with runtime.pressed_keys(["backward"]):
            while not runtime.stopped and not expired() and monotonic() < deadline:
                if _door_prompt(runtime, runtime.capture(), "exit_building"):
                    break
                runtime.sleep(0.10)
            else:
                if not runtime.stopped and not expired():
                    runtime.log("米友家装定位：后退 10 秒未找到出门提示，停止行动。")
                return False
        runtime.sleep(0.12)
    if runtime.stopped or expired():
        return False
    runtime.log("米友家装定位：复核出门提示并等待切换到室外。")
    return use_door(runtime, "exit_building", expired)
