"""Read the permanent journal. Never target a card, a gift badge or a jump arrow."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cache
import json
import re

import cv2
import numpy as np

from maapetit.agent.game_view import anchor_roi, hud_x
from maapetit.agent.layers.l1 import BasicOps, Command, Observation
from maapetit.agent.layers.l1.ops import text_key
from maapetit.agent.layers.l2.closed_loop import DetectionFailed
from maapetit.agent.layers.l2.paging import Fit, Move, RowList, Settled, Way, picture_change, push, until_still
from maapetit.agent.shared import footprint_ui
from maapetit.agent.shared.phone import phone_apps
from maapetit.agent.shared.world_hud import world_buttons
from maapetit.agent.task_control import TaskStopped
from maapetit.paths import app_root


@cache
def _names() -> tuple[dict[str, str], dict[str, int]]:
    items = json.loads((app_root() / "resource/data/footprints.json").read_text(encoding="utf-8"))["achievements"]
    return ({text_key(item["title"]): item["key"] for item in items},
            {text_key(item["group"]): item["group_no"] for item in items})


@dataclass(frozen=True)
class Card:
    key: str
    current: int | None = None
    target: int | None = None
    stamp: str | None = None
    ready: bool = False
    points: int | None = None
    luca: int | None = None
    lit: int | None = None


@dataclass(frozen=True)
class Row:
    y: float
    names: tuple[str, ...]
    cards: tuple[Card, ...]


@dataclass(frozen=True)
class Word:
    text: str
    x: float
    y: float


def _words(ops: BasicOps, seen: Observation, roi: tuple[int, int, int, int], zoom: float = 1.0) -> list[Word]:
    words = []
    for hit in seen.ocr(ops).read(roi, zoom=zoom, min_score=0.68):
        if hit.box:
            x, y, w, h = hit.box
            words.append(Word(hit.text.strip(), x + w / 2, y + h / 2))
    return words


def _ratio(line: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"(\d{1,7})[/／](\d{1,7})", line.replace(" ", "").replace(",", ""))
    return (int(match[1]), int(match[2])) if match else None


def _lit(seen: Observation, title: Word) -> int | None:
    # Count gold paw stamps, independent of the progress text (furniture may have been put away).
    sx, sy = seen.scales
    x, y = round(title.x / sx), round(title.y / sy)
    mask = cv2.inRange(seen.uniform()[y + 113:y + 169, max(0, x - 125):x + 125], np.array([20, 148, 200]), np.array([155, 234, 255]))
    boxes = cv2.connectedComponentsWithStats(mask)[2][1:]
    count = sum(1 for _, _, w, h, area in boxes if 17 <= w <= 38 and 15 <= h <= 37 and area >= 270)
    return count if 0 < count <= 5 else None


def _card(seen: Observation, title: Word, key: str, words: Sequence[Word], ops: BasicOps | None = None) -> Card | None:
    # Keep clipped rows as overlap anchors. Their numbers must wait for a whole view.
    sx, sy = seen.scales
    if title.y + 216 * sy > 692 or title.y < 152 * sy:
        return None
    below = [w for w in words if abs(w.x - title.x) < 108 * sx and 150 * sy < w.y - title.y < 232 * sy]
    date = next((w.text.replace("/", "-") for w in below if re.fullmatch(r"20\d\d/\d\d/\d\d", w.text)), None)
    amount = next((pair for w in below if abs(w.x - title.x) < 51 and (pair := _ratio(w.text))), None)
    ready = any(text_key(w.text) in footprint_ui.CLAIM for w in below)
    if sum([bool(date), bool(amount), ready]) != 1:
        return None
    if date:
        return Card(key, stamp=date)
    rewards = [w for w in below if w.y - title.y > 198 * sy and w.text.isdecimal()]
    points = next((int(w.text) for w in rewards if -47 * sx < w.x - title.x < 20 * sx), None)
    luca = next((int(w.text) for w in rewards if 48 * sx < w.x - title.x < 98 * sx), None)
    if ready and luca is None and ops is not None:
        # OCR often omits a single digit. Zoom only this reward when the button obscures progress.
        roi = (round(title.x + 50 * sx), round(title.y + 196 * sy), round(44 * sx), round(35 * sy))
        values = [w.text for w in _words(ops, seen, roi, 3.0) if w.text in ("1", "2", "3", "4", "5", "8")]
        luca = int(values[0]) if len(values) == 1 else None
    current, target = amount or (None, None)
    return Card(key, current, target, ready=ready, points=points, luca=luca, lit=_lit(seen, title))


def _selected(seen: Observation, tab: Word) -> bool:
    x, y = round(tab.x), round(tab.y)
    patch = seen.frame[max(0, y - 14):y + 14, max(0, x - 40):x + 40]
    return bool(patch.size and cv2.inRange(patch, np.array([35, 145, 190]), np.array([155, 240, 255])).mean() > 90)


class Journal(RowList[Row]):
    """The visible titles overlap even when only one row of rewards fits."""
    pitch = 350.0  # roughly 311 within a group and 388 across a heading
    shared = 1

    def __init__(self, ops: BasicOps):
        self.task = self.ops = ops
        self._wheel = False
        self.groups: dict[int, tuple[int, int]] = {}
        self._ends: set[int] = set()

    def look(self) -> Observation:
        if self.ops.stopped:
            raise TaskStopped("常驻足迹扫描已停止。")
        self.ops.wait(0.12)
        return self.ops.observe()

    def locate(self, seen: Observation) -> tuple[str, tuple[int, int] | None]:
        tabs = _words(self.ops, seen, footprint_ui.TOP_TABS)
        permanent = next((t for t in tabs if text_key(t.text) in footprint_ui.PERMANENT), None)
        if permanent:
            if _selected(seen, permanent) or not any(text_key(t.text) in footprint_ui.DAILY for t in tabs):
                return "permanent", None
            if any(text_key(t.text) in footprint_ui.DAILY and _selected(seen, t) for t in tabs):
                return "daily", (round(permanent.x), round(permanent.y))
            return "loading", None
        read = seen.ocr(self.ops)
        apps = phone_apps(seen.frame, seen.scales, read)
        if apps:
            return "phone", apps.get("络米足迹")
        buttons = world_buttons(seen.frame, seen.scales, read)
        return ("world", buttons.get("络米足迹")) if buttons else ("loading", None)

    def enter(self, seen: Observation, point: tuple[int, int] | None, key: str | None) -> Command:
        if key:
            return self.ops.press(key, post_delay=0.85)
        if not point:
            raise DetectionFailed("找不到络米足迹入口，请打开常驻页后重试。")
        return self.ops.click(*point, post_delay=0.85, basis=seen)

    def leave(self, origin: str) -> None:
        if self.ops.stopped or origin == "permanent":
            return
        seen = self.ops.observe()
        if self.locate(seen)[0] != "permanent":
            return
        if origin == "daily":
            for tab in _words(self.ops, seen, footprint_ui.TOP_TABS):
                if text_key(tab.text) in footprint_ui.DAILY:
                    self.ops.click(round(tab.x), round(tab.y), post_delay=0.4, basis=seen)
                    return
            return
        self.ops.press("menu", post_delay=0.65)
        if origin == "world" and self.locate(self.ops.observe())[0] == "phone":
            self.ops.press("menu", post_delay=0.5)

    def _way(self, direction: int, half: bool, wheel: bool) -> Way:
        distance = (52 if half else 104) * direction

        def send(seen: Observation) -> Command:
            if not self._on_page(seen):
                raise DetectionFailed("常驻页已经关闭，停止翻页。")
            x = hud_x(1100, seen.scales[0])
            if wheel:
                return self.ops.wheel(x, 404, dy=-120 * direction, ticks=1, basis=seen)
            return self.ops.drag((x, 404 + distance // 2), (x, 404 - distance // 2),
                                 duration_ms=260, end_hold_ms=230, post_delay=0.16, basis=seen)

        return Way(send, Move.about(distance, abs(distance) * 0.65))

    def scroll(self, seen: Observation, *, upward: bool, other_way: bool, half: bool) -> Move:
        usual, other = (self._way(-1 if upward else 1, half, w) for w in (self._wheel, not self._wheel))
        return push(self.ops, seen, (other, usual) if other_way else (usual, other), action="翻动常驻足迹")

    def prefer_other_way(self) -> None:
        self._wheel = not self._wheel

    def settle(self) -> Settled:
        return until_still(self.ops.observe(), self.look, lambda s: s.frame,
                           lambda a, b: picture_change(a, b, left=165, top=140, right=155, foot=40) < 1.8,
                           most=12, in_a_row=2)

    def _on_page(self, seen: Observation) -> bool:
        return any(text_key(t.text) in footprint_ui.PERMANENT and _selected(seen, t)
                   for t in _words(self.ops, seen, footprint_ui.TOP_TABS))

    def page(self, seen: Observation) -> list[Row]:
        if not self._on_page(seen):
            raise DetectionFailed("请确认已打开简体中文的常驻足迹页。")
        titles, headers = _names()
        sx, sy = seen.scales
        words = _words(self.ops, seen, anchor_roi((150, 77, 1056, 615), sx))
        titles_at: list[tuple[Word, str]] = []
        for word in words:
            name = text_key(word.text)
            if name in headers and word.x < 450:
                matches = [r for w in words if w.x > 1040 and abs(w.y - word.y) < 15 and (r := _ratio(w.text))]
                if len(matches) == 1 and 0 <= matches[0][0] <= matches[0][1]:
                    self.groups[headers[name]] = matches[0]
            if name in titles and 148 * sy < word.y < 680:
                titles_at.append((word, titles[name]))
            if "已经到底" in word.text and word.y > 400:
                self._ends.add(seen.seq)
        rows: list[Row] = []
        for title, key in sorted(titles_at, key=lambda pair: pair[0].y):
            if rows and abs(rows[-1].y - title.y) < 12:
                continue
            line = sorted(((w, k) for w, k in titles_at if abs(w.y - title.y) < 12), key=lambda p: p[0].x)
            cards = tuple(c for w, k in line if (c := _card(seen, w, k, words, self.ops)))
            rows.append(Row(title.y, tuple(k for _, k in line), cards))
        if not rows:
            raise DetectionFailed("常驻足迹卡片未读清，请确认列表已加载。")
        return rows

    def against(self, one: Row, other: Row) -> Sequence[int]:
        return [0 if set(one.names).intersection(other.names) else 2]

    def fits(self, before: Sequence[Row], after: Sequence[Row]) -> tuple[Fit, ...]:
        # Headings add a variable gap. Measure travel on the actual common row.
        return tuple(replace(fit, went=before[max(0, fit.rows)].y - after[max(0, -fit.rows)].y)
                     for fit in super().fits(before, after))

    def numbered(self, page: Sequence[Row]) -> dict[int, Row]:
        # Heading gaps and a 16:10 viewport change the distance between adjacent titles.
        return dict(enumerate(page))

    def rests(self, seen: Observation) -> tuple[float, float]:
        return 205 * seen.scales[1], 198 * seen.scales[1]

    def room_below(self, seen: Observation, page: Sequence[Row]) -> bool:
        return bool(page and page[-1].y < 300 and seen.seq in self._ends)

    def part_shown(self, seen: Observation) -> tuple[float, float] | None:
        mask = cv2.inRange(seen.frame[145:710, 1200:], np.array([153, 190, 153]), np.array([255, 255, 255]))
        bars = [(y + 145, h) for x, y, w, h, _ in cv2.connectedComponentsWithStats(mask)[2][1:]
                if 5 <= w <= 16 and h >= 15]
        if len(bars) != 1:
            return None
        y, h = bars[0]
        sy = seen.scales[1]
        top, bottom = 183 * sy, 720 - 29 * sy
        return max(0, (int(y) - top) / (bottom - top)), min(1, (int(y + h) - top) / (bottom - top))
