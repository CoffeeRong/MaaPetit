"""Read individual servings in the shop's seven-column dish picker."""

from __future__ import annotations

import re
from collections.abc import Callable, Container, Generator, Iterator, Mapping, Set
from concurrent.futures import Executor, Future, wait
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
from enum import Enum, auto
from functools import partial
from math import sqrt
from statistics import median
from typing import Self

import cv2
import numpy as np

from maapetit.agent.frame_stream import InputFrameQuiet
from maapetit.agent.glenn_food_view import ShopView, centered, detail, inventory
from maapetit.agent.glenn_goods import safe_click
from maapetit.agent.glenn_sell_vision import (
    BUBBLE_SLIDER_QTY_SEARCH_ROI,
    GridSlot,
    badge_digits,
    compute_grid_fingerprint,
    detect_grid_slots,
    grid_frames_similar,
    is_glenn_sell_screen,
    quantity_digits,
    read_badge,
    read_number,
    read_slider,
    recognize_line,
)
from maapetit.agent.image_ocr import ImageOCR, worker_ocr
from maapetit.agent.img_types import F32Array, Frame, MaskBool
from maapetit.agent.task_control import task_time


class NonDish(Enum):
    MATERIAL = auto()


type ShopNames = Mapping[str, str | NonDish]


class Unreadable(ValueError):
    """A price, quantity or stack identity could not be verified."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Unreadable(message)


def _capture_response(rt: ShopView, deadline: float) -> Frame:
    # Each Quiet costs one 200 ms host wait. Keep the original input watermark
    # and only start another wait when it fits in the caller's remaining time.
    retries = 2
    while True:
        try:
            return rt.capture()
        except InputFrameQuiet:
            rt.runtime.check_stopped()
            if not retries or deadline - task_time.monotonic() < 0.2:
                raise
            retries -= 1


def wait_frame(rt: ShopView, ready: Callable[[Frame], bool], timeout: float = 0.7) -> Frame | None:
    """Return only an observed match. A stalled stream is never a new page."""
    deadline = task_time.monotonic() + timeout
    while task_time.monotonic() < deadline:
        rt.runtime.check_stopped()
        frame = _capture_response(rt, deadline)
        if ready(frame):
            return frame
    return None


def require_frame(rt: ShopView, ready: Callable[[Frame], bool], message: str) -> Frame:
    frame = wait_frame(rt, ready)
    if frame is None:
        raise Unreadable(message)
    return frame


def wheel(rt: ShopView, x: int, y: int, ticks: int) -> None:
    require(rt.move(x, y), "无法定位滚动区域")
    # Let Unity see the new pointer position before sending the wheel event.
    rt.capture()
    require(rt.scroll(x, y, dy=120 * ticks), "滚动失败")


def picker_open(frame: Frame) -> bool:
    frame = centered(frame)
    # Sample both footer buttons away from the pointer left at (829, 531)
    # by the opening click. It can cover the right end of Confirm.
    # Confirm is grey while the last check is off and the total is zero.
    return float(frame[550:556, 486:492].mean()) < 105 and float(frame[550:556, 705:711].mean()) < 145 and all(
        float(frame[y : y + 6, x : x + 6].mean()) > 185 for x, y in ((303, 215), (962, 448), (635, 508))
    )


@dataclass(frozen=True)
class Cell:
    x: int
    y: int
    patch: Frame = field(compare=False, repr=False)


def read_price(rt: ImageOCR, patch: Frame) -> int:
    value, _ = read_number(rt.context, np.ascontiguousarray(patch), min_score=0.82)
    if not value:
        value, _ = read_number(rt.context, cv2.resize(patch, None, fx=3, fy=3), min_score=0.65)
    if not value:
        raise Unreadable("单价识别失败")
    return value


def read_numbers(rt: ImageOCR, patches: list[Frame], dot: Frame) -> list[int] | None:
    # OCR often merges repeated single digits across whitespace. Draw one
    # explicit boundary per pair and reject any missing or extra separators.
    line = np.hstack([piece for patch in patches for piece in (patch, dot)][:-1])
    for text, score in recognize_line(rt.context, line):
        parts = [part.strip() for part in text.split(".")]
        if score >= 0.98 and len(parts) == len(patches) and all(re.fullmatch(r"[1-9][0-9]*", p) for p in parts):
            return [int(p) for p in parts]
    return None


def read_price_row(rt: ImageOCR, patches: list[Frame]) -> list[int]:
    if len(patches) > 1:
        dot = np.full_like(patches[0][:, :12], patches[0][0, 0])
        cv2.putText(dot, ".", (0, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (60, 65, 71), 1, cv2.LINE_AA)
        if (prices := read_numbers(rt, patches, dot)) is not None:
            return prices
    return [read_price(rt, patch) for patch in patches]


def price_coins(frame: Frame) -> list[tuple[int, int]]:
    hsv = cv2.cvtColor(frame[250:476, 300:975], cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv, np.array([12, 110, 165], np.uint8), np.array([32, 255, 255], np.uint8))
    return sorted(
        (int(y + 250 + h // 2), int(x + 300 + w))
        for x, y, w, h, area in cv2.connectedComponentsWithStats(gold)[2]
        if 13 < x < 644
        and 14 <= y <= 192
        and 14 <= w <= 21
        and 14 <= h <= 21
        and area >= 115
        and abs((x + w - 61 + 46) % 91.5 - 46) < 14
        # Gold fruit on a skewer can match the coin mask. Real coins have
        # bare panel immediately above and below, outside the dish artwork.
        and frame[250 + y - 3, 300 + x + w // 2, 1] > 180
        and frame[250 + y + h + 2, 300 + x + w // 2, 1] > 180
    )


def picker_aligned(coins: list[tuple[int, int]]) -> bool:
    # Independent rounding of the two rows gives pitches of 105–107 px.
    return len(coins) == 14 and 293 <= coins[0][0] <= 294 and 399 <= coins[-1][0] <= 400


def next_picker_page(
    rt: ShopView, previous_y: tuple[int, int], remaining: int, *, read_only: bool = False
) -> Frame:
    # A wheel step is 70 px, a row is ~106 px. Even identical pages
    # shift by 2-3 px. At the end Unity clamps the last row to y=435.
    missing_row = False

    def arrived(img: Frame) -> bool:
        nonlocal missing_row
        if not picker_open(img):
            missing_row = False
            return False
        coins = price_coins(img)
        if remaining <= 14:
            if len(coins) >= remaining and 433 <= coins[-1][0] <= 437:
                return True
            # During the final rebound a read-only scan can already see exactly
            # the new rows. Wait for the clamp before targeting any checkbox.
            if not read_only or len(coins) != remaining:
                return False
            for offset in range(0, remaining, 7):
                origin = previous_y[offset // 7]
                row = coins[offset : offset + 7]
                if not (6 <= row[0][0] - origin <= 26 and row[-1][0] - row[0][0] <= 3):
                    return False
            return True
        if len(coins) != 14:
            # A full page is required here. Unity can move the first row
            # to its next position but leave the second row entirely blank.
            # Only restart a read-only scan, never edit a partial page.
            blank = (
                read_only
                and len(coins) == 7
                and 1 <= coins[0][0] - previous_y[0] <= 4
                and coins[-1][0] - coins[0][0] <= 3
                and np.count_nonzero(img[326:389, 320:946, 1] < 175) < 100
            )
            if missing_row and blank:
                raise Unreadable("逐份列表翻页缺少第二行")
            missing_row = blank
            return False
        missing_row = False
        # Rounding can shift a single row by one pixel on the same page.
        top = coins[0][0] - previous_y[0]
        bottom = coins[-1][0] - previous_y[1]
        return 1 <= top <= 4 and 1 <= bottom <= 4 and top + bottom >= 3

    return require_frame(rt, arrived, "逐份列表未能确认翻页")


def price_rows(frame: Frame, remaining: int) -> list[list[Cell]]:
    require(picker_open(frame), "未检测到逐份选择窗口")
    coins = price_coins(frame)
    crops: list[list[Cell]] = []
    for y, right in coins:
        # The coin and the number are centered together, so the offset depends on digit count.
        dark = frame[y - 8 : y + 9, right + 1 : right + 49, 2] < 155
        cols = np.flatnonzero(dark.any(axis=0))
        if len(cols) < 3 or cols[0] > 6:
            continue
        width = int(cols[-1]) + 5
        patch = frame[y - 11 : y + 11, right + 1 : right + width + 1]
        require(np.count_nonzero((patch[:, :, 2] < 145).any(axis=1)) >= 8, "单价截断")
        if not crops or y - crops[-1][0].y > 6:
            crops.append([])
        crops[-1].append(Cell(right - 10 + width // 2, y, patch.copy()))
    rows = crops[-((remaining + 6) // 7) :]
    for row in rows:
        row.sort(key=lambda cell: cell.x)
        aligned = all(abs(cell.x - (365 + i * 91.5)) < 12 for i, cell in enumerate(row))
        require(len(row) <= 7 and aligned, "逐份价格缺列")
    require(rows, "未找到单价")
    return rows


def _rim_mask() -> MaskBool:
    y, x = np.ogrid[-37:38, -37:38]
    radius_sq = x * x + y * y
    return (radius_sq >= 26**2) & (radius_sq <= 38**2)


_RIM = _rim_mask()


def checked(frame: Frame, cell: Cell) -> bool:
    # A selected serving has a bright circular border, outside the icon.
    x, y = cell.x, cell.y - 49
    patch = frame[y - 37 : y + 38, x - 37 : x + 38, 1]
    # Compare against the paper around this icon. HDR tone mapping can
    # put even the brightest selected border below the SDR background.
    paper = float(patch[:6, :6].mean())
    return int(np.count_nonzero((patch > paper + 10) & _RIM)) > 540


def match_checks(rt: ShopView, cells: list[tuple[Cell, bool]], frame: Frame) -> None:
    for _ in range(3):
        require(picker_open(frame), "逐份选择已关闭")
        for cell, wanted in cells:
            if checked(frame, cell) == wanted:
                continue
            # Moving to the next cell before Unity sees button-up drags the list.
            # Advance on the checkmark itself, not a fixed click/settling delay.
            require(safe_click(rt, cell.x, cell.y - 49, post_delay=0), "调整勾选失败")
            del frame
            changed = wait_frame(rt, lambda img, cell=cell, wanted=wanted: checked(img, cell) == wanted, 0.18)
            if changed is None:
                frame = rt.capture()
                break
            frame = changed
            del changed
            require(picker_open(frame), "逐份选择已关闭")
        if all(checked(frame, c) == wanted for c, wanted in cells):
            return
    raise Unreadable("个别份数未按方案勾选")


def page_cells(frame: Frame, remaining: int) -> list[Cell]:
    rows = price_rows(frame, remaining)
    count = min(remaining, 14)
    require([len(row) for row in rows] == [min(count - i, 7) for i in range(0, count, 7)], "逐份列表页不完整")
    return [cell for row in rows for cell in row]


def _read_page(cells: list[Cell]) -> list[int]:
    rt = worker_ocr()
    return [
        price
        for i in range(0, len(cells), 7)
        for price in read_price_row(rt, [cell.patch for cell in cells[i : i + 7]])
    ]


def verified_prices(prices: list[int], count: int, total: int) -> list[int]:
    require(len(prices) == count and sum(prices) == total, "逐份数量或总价不符")
    return prices


@contextmanager
def pending_read[T](worker: Executor, read: Callable[[], T]) -> Generator[Future[T]]:
    """Keep Maa recognition serial and scoped to the current inventory slot."""
    job = worker.submit(read)
    del read  # Do not retain a finished page's screenshot until the entire stack closes.
    try:
        yield job
    finally:
        # Drain any active call before recovery or teardown uses its context.
        if not job.done() and not job.cancel():
            wait([job])


def scan_prices(
    rt: ShopView,
    frame: Frame,
    count: int,
    total: int,
    worker: Executor,
    dismiss: Callable[[], None] | None = None,
    *,
    keep: Set[int] = frozenset(),
) -> list[int]:
    # The layout is needed for both input and recognition. Only send the
    # immutable price crops to the worker, never the entire picker image.
    with ExitStack() as reads:
        pages = []
        for offset in range(0, count, 14):
            remaining = count - offset
            cells = page_cells(frame, remaining)
            pages.append(reads.enter_context(pending_read(worker, partial(_read_page, cells))))
            if keep:
                # Edits are provisional until every price matches in order.
                match_checks(rt, [(c, i not in keep) for i, c in enumerate(cells, offset)], frame)
            del frame  # The worker owns the price crops.
            if remaining <= 14:
                if dismiss:
                    dismiss()
                break
            bounds = min(c.y for c in cells), max(c.y for c in cells)
            if keep:
                wheel(rt, 641, 329, -3)
            else:
                require(rt.scroll(641, 329, dy=-360), "逐份列表滚动失败")
            # The next iteration reads this frame after the previous binding was deleted.
            frame = next_picker_page(rt, bounds, remaining - 14, read_only=not keep)  # noqa: F841
        prices = [price for page in pages for price in page.result()]
    return verified_prices(prices, count, total)


@dataclass(frozen=True)
class Selection:
    worker: Executor
    dish: Dish
    keep: set[int]
    upcoming: GridSlot | None = None


def servings(rt: ShopView, open_page: Callable[[], Frame], target: Selection) -> list[int]:
    expected = target.dish.prices
    prices = scan_prices(rt, open_page(), len(expected), sum(expected), target.worker, keep=target.keep)
    require(prices == expected, "单价已变化")
    return prices


def normalize(name: str) -> str:
    return re.sub(r"[\W_]", "", name.casefold())


def read_stamina(text: str) -> int:
    energy = re.search(r"strength\s*[+＋]?\s*(\d+)|(\d+)\s*(?:力气|力氣|体力|體力)", text, re.IGNORECASE)
    if not energy:
        raise Unreadable("未读到体力")
    return int(energy[1] or energy[2])


def empty_selection(rt: ShopView, frame: Frame) -> bool:
    text = "".join(h.text for h in rt.ocr(frame=frame, roi=(635, 600, 220, 100)))
    return bool(re.search("选择出售物品|選擇出售物品|selectitems", normalize(text))) and not re.search(r"\d", text)


def filter_food(rt: ShopView) -> None:
    frame = rt.capture()
    require(is_glenn_sell_screen(rt, frame), "请在格连商店出售界面开始")
    require(empty_selection(rt, frame), "请先清空待售列表")

    def consumables(img: Frame) -> bool:
        # The selected category has a dark circular background behind the icon.
        img = inventory(img)
        y = img.shape[0] // 2 - 145
        return float((img[y - 22 : y + 22, 1196:1244, 1] < 100).mean()) > 0.35

    def menu_open(img: Frame) -> bool:
        return float((img[364:643, 853:1033, 1] < 100).mean()) > 0.5

    if not consumables(frame):
        require(safe_click(rt, 1220, 215, post_delay=0), "切换消耗品失败")
        require_frame(rt, consumables, "未进入消耗品")
    rt.panel = "filter"
    require(safe_click(rt, 948, 680, post_delay=0), "打开筛选失败")
    require_frame(rt, menu_open, "未打开筛选")
    wheel(rt, 945, 520, -5)
    frame = rt.capture()
    deadline = task_time.monotonic() + 1.5
    while True:
        hits = rt.ocr(frame=frame, roi=(840, 510, 214, 90))
        food = next((h for h in hits if normalize(h.text) in {"food", "食物", "食品", "料理", "美食"}), None)
        if food and 530 <= food.box[1] <= 560:
            break
        require(task_time.monotonic() < deadline and menu_open(frame), "未找到食物筛选")
        frame = rt.capture()
    require(safe_click(rt, 948, food.box[1] + food.box[3] // 2, post_delay=0), "筛选失败")
    del frame  # The filter image is not needed while scrolling the inventory.
    require_frame(rt, lambda img: not menu_open(img), "筛选未关闭")
    rt.panel = "shop"
    # Choosing the active filter again preserves the previous scroll offset.
    before = rt.capture()
    for _ in range(20):
        initial = compute_grid_fingerprint(inventory(before))
        frame, at_top = scroll_grid(rt, initial, 10)
        if at_top or same_grid(initial, frame):
            require(is_glenn_sell_screen(rt, frame), "商店界面已变化")
            return
        before = frame
    raise Unreadable("背包未回到顶部")


def grid_rows(frame: Frame) -> list[list[GridSlot]]:
    rows: dict[int, list[GridSlot]] = {}
    for s in detect_grid_slots(inventory(frame)):
        rows.setdefault(s.row, []).append(s)
    return [
        row
        for row in rows.values()
        if min(s.cy for s in row) >= 78 and max(s.cy for s in row) <= frame.shape[0] - 110
    ]


def same_grid(before: F32Array, after: Frame) -> bool:
    return grid_frames_similar(before, compute_grid_fingerprint(inventory(after)))


def blank_edge(frame: Frame, ticks: int) -> bool:
    # A whole row of bare panel is exposed only beyond the ends of the list.
    # Even unoccupied inventory slots have a visible ring on the resting grid.
    frame = inventory(frame)
    band = frame[68:137] if ticks > 0 else frame[-172:-105]
    green = band[:, 907:1167, 1]
    return bool(green.min() > 190 and np.ptp(green) < 5)


def scroll_grid(rt: ShopView, initial: F32Array, ticks: int) -> tuple[Frame, bool]:
    # At either end Unity overscrolls and springs back. An unchanged first
    # capture means nothing until we have actually seen the list move.
    for _ in range(2):
        wheel(rt, 1035, 350, ticks)
        deadline = task_time.monotonic() + 1.2
        frame = _capture_response(rt, deadline)
        previous = initial
        bounced = False
        moving = False
        stable = 0
        while task_time.monotonic() < deadline:
            rt.runtime.check_stopped()
            current = compute_grid_fingerprint(inventory(frame))
            moving |= not grid_frames_similar(initial, current)
            bounced |= moving and blank_edge(frame, ticks)
            if moving and grid_frames_similar(previous, current, max_mad=1.0):
                stable += 1
                if stable >= 2:
                    # At the apex of the top bounce even several successive frames
                    # can match. A resting grid starts within one row of y=78.
                    rows = grid_rows(frame)
                    # On a downward scroll, grid_rows may discard a clipped
                    # first row (including a raised selection badge). The
                    # overlap check validates the remaining rows by identity.
                    if rows and (ticks < 0 or rows[0][0].cy <= 150):
                        # Require the icons to return after overscroll. Otherwise
                        # the caller still probes the boundary with another wheel.
                        edge = rows[0][0].cy <= 115 if ticks > 0 else rows[-1][0].cy >= frame.shape[0] - 135
                        return frame, bounced and edge and not blank_edge(frame, ticks)
            else:
                stable = 0
            previous = current
            frame = rt.capture()
        rt.runtime.check_stopped()
        require(not moving, "背包滚动未稳定")
        # A short list that fits entirely in the viewport may not bounce.
        rows = grid_rows(frame)
        if rows and rows[-1][0].cy < frame.shape[0] - 180 and same_grid(initial, frame):
            return frame, True
        del frame
    raise Unreadable("未能确认背包滚动")


@dataclass
class GridSnapshot:
    fingerprint: F32Array
    icons: dict[tuple[int, int], Frame]

    @classmethod
    def capture(cls, frame: Frame, rows: list[list[GridSlot]]) -> Self:
        grid = inventory(frame)
        icons = {
            (slot.cx, slot.cy): grid[slot.cy - 16 : slot.cy + 16, slot.cx - 16 : slot.cx + 16].copy()
            for row in rows for slot in row
        }
        return cls(compute_grid_fingerprint(grid), icons)


def match_icon(before: GridSnapshot, a: GridSlot, after: Frame, b: GridSlot) -> tuple[float, int]:
    # The inventory follows a curve. Align the icon locally inside its own
    # tile so a raised quantity badge cannot shift the comparison crop.
    after = inventory(after)
    icon = before.icons[a.cx, a.cy]
    area = after[b.cy - 28 : b.cy + 28, b.cx - 28 : b.cx + 28]
    distance = cv2.matchTemplate(area, icon, cv2.TM_SQDIFF)
    error, _, (_, y), _ = cv2.minMaxLoc(distance)
    # Correct the detected center by the actual template offset. A flat
    # template has no visual anchor, so keep the measured center in that case.
    offset = y - 12 if np.ptp(icon) else 0
    return sqrt(error / icon.size), a.cy - b.cy - offset


def overlap(before: GridSnapshot, after: Frame, rows: list[list[GridSlot]], new: list[list[GridSlot]]) -> int:
    require(rows and new, "无法确认背包内容")
    if same_grid(before.fingerprint, after):
        require([len(row) for row in rows] == [len(row) for row in new], "背包格子识别不一致")
        return len(rows)
    # Five ticks move at most 356 px. The template search reaches 12 px
    # from the detected center, so discard impossible pairs before matching.
    candidates = []
    for n in range(1, min(len(rows), len(new)) + 1):
        pairs = list(zip(rows[-n:], new[:n]))
        if any(len(left) != len(right) for left, right in pairs):
            continue
        if not -12 < median(a.cy - b.cy for a, b in zip(*pairs[0])) <= 368:
            continue
        matches = [[match_icon(before, a, after, b) for a, b in zip(left, right)] for left, right in pairs]
        shifts = [median(dy for _, dy in row) for row in matches]
        shift = median(shifts)
        if not 0 < shift <= 356 or any(abs(delta - shift) > 6 for delta in shifts):
            continue
        # A mismatched row cannot be rescued by several identical rows.
        errors = [float(np.mean([score for score, _ in row])) for row in matches]
        if max(errors) < 30:
            candidates.append((float(np.mean(errors)), n))
    candidates.sort()
    require(candidates, "背包翻页未能对齐")
    require(len(candidates) == 1 or candidates[1][0] - candidates[0][0] > 1, "背包翻页存在多个匹配位置")
    return candidates[0][1]


def grid(
    rt: ShopView, cursor: ScanCursor | None = None, targets: Container[int] | None = None
) -> Iterator[tuple[int, GridSlot, GridSlot | None]]:
    rows = grid_rows(rt.capture())
    bottom = False
    skip = index = 0
    for _ in range(30):
        require(rows and all(len(row) == 4 for row in rows[:-1]), "背包格子不完整")
        slots = [slot for row in rows[skip:] for slot in row]
        page = [(i, slot) for i, slot in enumerate(slots, index) if targets is None or i in targets]
        index += len(slots)
        for i, (position, slot) in enumerate(page):
            # A scan releases its first slot, making it a safe hover witness
            # at the page boundary. Preselection leaves checked slots alone.
            upcoming = page[i + 1][1] if i + 1 < len(page) else None
            if cursor and upcoming is None and len(page) > 1:
                upcoming = page[0][1]
            yield position, slot, upcoming
        # Five wheel ticks move at most 356 px. Leave a full tile below the
        # clipped top edge, even if the last few attempted items were refused.
        previous = cursor.previous if cursor and not bottom else None
        carry = previous if previous and previous in slots and previous.cy >= 460 else None
        if cursor and not carry:
            cursor.clear(rt)
            # A missed cancel badge must not leave a hidden selection on an earlier page.
            before = require_frame(rt, lambda img: empty_selection(rt, img), "请检查残留勾选")
        else:
            before = rt.capture()
        if bottom:
            return
        if cursor and carry:
            cursor.released = None
            before = wait_for_hover(rt, before, carry)
            require(selected(before, carry), "翻页前勾选状态已变化")
        if targets is not None and rt.picker_closed:
            # At a page boundary there is no upcoming target to hover.
            # Wait for the grid to accept pointer input before scrolling it.
            # Checked icons may not enlarge on hover.
            witness = next((s for row in rows for s in row if not selected(before, s)), rows[0][0])
            before = wait_for_hover(rt, before, witness)
        snapshot = GridSnapshot.capture(before, rows)
        frame, bottom = scroll_grid(rt, snapshot.fingerprint, -5)
        new = grid_rows(frame)
        # A clipped top row can leave isolated badge detections. Omit it
        # only on scroll: overlap must still prove the next row was visited.
        if len(new) > 1 and len(new[0]) < 4:
            new = new[1:]
        skip = overlap(snapshot, frame, rows, new)
        if cursor and carry:
            # Remap by the verified row correspondence, not by the wheel delta.
            moved = next(
                (b for old, fresh in zip(rows[-skip:], new[:skip]) for a, b in zip(old, fresh) if a == carry),
                None,
            )
            if moved is None or not selected(frame, moved):
                raise Unreadable("翻页后未找到原勾选物品，请检查待售列表")
            cursor.previous = moved
        if same_grid(snapshot.fingerprint, frame):
            if carry and cursor:
                cursor.clear(rt)
                require_frame(rt, lambda img: empty_selection(rt, img), "请检查残留勾选")
            return
        rows = new
        del before, frame, snapshot  # The suspended generator only needs slot coordinates.
    raise Unreadable("背包滚动次数超限")


def label_crop(frame: Frame) -> Frame:
    return detail(frame)[187:327, 550:880].copy()


# Price and slider move together within this panel. The tile is anchored
# independently at the top right, even when the game is taller than 16:9.
_x, _y, _w, _h = BUBBLE_SLIDER_QTY_SEARCH_ROI
_SLIDER = (_x - 600, _y - 389, _w, _h)


@dataclass(frozen=True)
class Stack:
    panel: Frame
    badge: Frame

    @classmethod
    def capture(cls, frame: Frame, slot: GridSlot) -> Self:
        x, y, w, h = slot.selected_badge_roi
        return cls(detail(frame)[389:472, 600:866].copy(), inventory(frame)[y : y + h, x : x + w].copy())

    def quantity(self, rt: ImageOCR) -> int | None:
        count = read_slider(rt, self.panel, _SLIDER)
        return count if count is not None else read_badge(rt, self.badge)


def amount_badges(frame: Frame) -> Iterator[tuple[int, int, int, int]]:
    # Price badge moves with the slider when selecting part of a stack.
    gold = cv2.inRange(
        cv2.cvtColor(frame[:55, :265], cv2.COLOR_BGR2HSV),
        np.array([15, 110, 150], dtype=np.uint8),
        np.array([32, 255, 255], dtype=np.uint8),
    )
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(gold)[2]:
        if w >= 44 and 22 <= h <= 39:
            yield int(x) + 25, int(y), int(w) - 24, int(h)


def amount(rt: ImageOCR, frame: Frame) -> int:
    # Accept only the entire price, never a substring of a longer number.
    for x, y, w, h in amount_badges(frame):
        crop = np.ascontiguousarray(frame[y : y + h, x : x + w])
        for text, score in recognize_line(rt.context, crop):
            if score >= 0.8 and re.fullmatch(r"[1-9][0-9]*", text.strip()):
                return int(text)
    raise Unreadable("未读到售价")


def badge_pair(frame: Frame) -> list[Frame] | None:
    # Both badges have the same font and contrast. Keep the native scale.
    quantity = quantity_digits(frame, _SLIDER)
    badges = list(amount_badges(frame))
    if quantity is None or len(badges) != 1:
        return None
    x, y, w, h = badges[0]
    total = badge_digits(frame[y + 3 : y + h - 3, x : x + w - 3])
    patches = []
    for crop in (quantity, total):
        height, width = crop.shape[:2]
        if height > 28:
            return None
        top = (28 - height) // 2
        patch = np.full((28, width + 2, 3), 255, np.uint8)
        patch[top : top + height, 1:-1] = crop
        patches.append(patch)
    return patches


def stack_numbers(rt: ImageOCR, stack: Stack) -> tuple[int | None, int]:
    if (patches := badge_pair(stack.panel)) is not None:
        dot = np.full((28, 10, 3), 255, np.uint8)
        cv2.putText(dot, ".", (1, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 2, cv2.LINE_AA)
        numbers = read_numbers(rt, patches, dot)
        if numbers is not None and numbers[0] <= 99:
            return numbers[0], numbers[1]
    return stack.quantity(rt), amount(rt, stack.panel)


@dataclass(frozen=True)
class Dish:
    slot: int
    name: str
    stamina: int
    buff: bool
    perfect: bool
    prices: list[int]


def badges(frame: Frame, slot: GridSlot) -> tuple[bool, bool]:
    frame = inventory(frame)
    x, y = slot.cx, slot.cy
    hsv = cv2.cvtColor(frame[y - 31 : y - 10, x - 31 : x - 10], cv2.COLOR_BGR2HSV)
    buff = cv2.inRange(hsv, np.array([33, 85, 125], dtype=np.uint8), np.array([85, 255, 255], dtype=np.uint8))
    # The star has a cream fill and a gold rim. HDR tone mapping can lower
    # both red and green below the SDR threshold, as can the panel background.
    badge = frame[y + 10 : y + 30, x - 30 : x - 10]
    blue, green, red = cv2.split(badge)
    # The top center is inside the star. An ordinary gold tile also has a
    # cream background, but only outside its curved edge in the lower left.
    cream = cv2.inRange(
        badge[:8, 6:16], np.array([150, 212, 230], dtype=np.uint8), np.array([230, 255, 255], dtype=np.uint8)
    )
    rim = (cv2.subtract(red, blue) > 110) & (cv2.subtract(green, blue) > 65)
    perfect = cv2.countNonZero(cream) > 24 and np.count_nonzero(rim) > 60
    return cv2.countNonZero(buff) > 80, perfect


def selected(frame: Frame, slot: GridSlot) -> bool:
    # Orange fruit on a dark plate can satisfy the fish detector. Check the
    # actual cancel badge above the icon, including its width.
    frame = inventory(frame)
    x, y = slot.cx, slot.cy
    b, g, r = cv2.split(frame[y - 35 : y - 9, x - 2 : x + 33])
    orange = (r > 195) & (g < 157) & (b < 109)
    return bool(orange.sum() > 120 and orange.sum(axis=0).astype(bool).sum() >= 14)


RELEASE_TIMEOUT = 0.32


def verify_released(rt: ShopView, slot: GridSlot, *, deadline: float | None = None) -> Frame:
    def released(img: Frame) -> bool:
        return not selected(img, slot)

    # The picker may have consumed the entire release timeout. Always check
    # a fresh frame before retrying, even if the last observed badge was stale.
    remaining = RELEASE_TIMEOUT if deadline is None else deadline - task_time.monotonic()
    if remaining <= 0:
        frame = rt.capture()
        if released(frame):
            return frame
        frame = None
    else:
        frame = wait_frame(rt, released, remaining)
    if frame is None:
        require(safe_click(rt, *slot.cancel_btn_xy, post_delay=0), "取消勾选失败")
        frame = wait_frame(rt, released, RELEASE_TIMEOUT)
        if frame is None:
            raise Unreadable("无法确认已取消勾选")
    return frame


def clear_slot(rt: ShopView, slot: GridSlot) -> None:
    if not rt.stopped:
        require(safe_click(rt, *slot.cancel_btn_xy, post_delay=0), "取消勾选失败")
        verify_released(rt, slot)


@dataclass
class ScanCursor:
    worker: Executor
    # Keep the detail panel open between adjacent stacks. Release the previous
    # stack only after the new one has focus. A scroll must remap the previous tile before it can be released.
    previous: GridSlot | None = None
    upcoming: GridSlot | None = None
    # Latest shop frame. Only reuse it for another click after focus verifies release.
    released: Frame | None = None
    toast_background: Frame | None = None

    def before_click(self, rt: ShopView) -> Frame:
        frame, self.released = self.released, None
        return frame if frame is not None else rt.capture()

    @contextmanager
    def focus[T](self, rt: ShopView, slot: GridSlot, read: Callable[[], T]) -> Generator[T]:
        previous, self.previous = self.previous, slot
        assert previous is not None
        with pending_read(self.worker, read) as details:
            del read  # Release OCR crops when the worker finishes, even with the picker open.
            require(safe_click(rt, *previous.cancel_btn_xy, post_delay=0), "取消勾选失败")
            deadline = task_time.monotonic() + RELEASE_TIMEOUT
            try:
                # Separate clicks by a new game frame. If a picker is needed,
                # Unity can finish releasing the old tile while it opens.
                self.released = rt.capture()
                yield details.result()
            finally:
                if not rt.stopped and rt.panel == "shop":
                    self._check_release(rt, previous, deadline)

    def _check_release(self, rt: ShopView, previous: GridSlot, deadline: float) -> None:
        # The picker may have cleared or replaced the frame while focus yielded.
        if self.released is None or selected(self.released, previous):
            self.released = verify_released(rt, previous, deadline=deadline)

    def clear(self, rt: ShopView) -> None:
        self.released = None
        if self.previous:
            if rt.picker_closed:
                wait_for_hover(rt, rt.capture(), self.previous)
            clear_slot(rt, self.previous)
            self.previous = None


def scan_servings(rt: ShopView, slot: GridSlot, count: int, total: int, cursor: ScanCursor) -> list[int]:
    with Picker(rt, slot, count) as picker:
        def dismiss() -> None:
            closed = picker.close(confirm=False)
            cursor.released = wait_for_hover(rt, closed, cursor.upcoming) if cursor.upcoming else closed

        return scan_prices(rt, picker.open(read_only=True), count, total, cursor.worker, dismiss)


def select_servings(
    rt: ShopView, slot: GridSlot, target: Selection, *, reduced: bool, verify: Callable[[], None] | None = None
) -> Frame:
    with Picker(rt, slot, len(target.dish.prices)) as picker:
        def open_page() -> Frame:
            frame = picker.open(read_only=not target.keep, reduced=reduced)
            if verify:
                verify()
            return frame

        servings(rt, open_page, target)
        return picker.close(confirm=bool(target.keep))


def cancel_hovered(img: Frame) -> bool:
    # The button outline is a positive signal that Unity accepts input.
    stripe = img[505:523, 469:577]
    return bool(np.count_nonzero((stripe[:, :, 2] > 215) & (stripe[:, :, 0] < 100)) > 100)


@dataclass
class Picker:
    view: ShopView
    slot: GridSlot
    count: int
    closed: bool = False

    def __enter__(self) -> Self:
        require(safe_click(self.view, 829, 531, post_delay=0), "打开逐份选择失败")
        self.view.panel = "picker"
        return self

    def open(self, *, read_only: bool, reduced: bool = False) -> Frame:
        rt = self.view
        count = self.count
        pointer_ready = False

        def ready(img: Frame) -> bool:
            nonlocal pointer_ready
            if not picker_open(img):
                return False
            if not pointer_ready and (count > 14 or read_only):
                require(rt.move(521, 544), "无法定位取消按钮")
                pointer_ready = True
                return False
            coins = price_coins(img)
            if count > 14:
                # Full row pitch can precede hit testing. Never send the
                # first wheel event to a dialog still opening.
                return cancel_hovered(img) and (bool(coins) if reduced else picker_aligned(coins))
            if read_only and len(coins) == count and coins[0][0] == 299:
                return cancel_hovered(img)
            return len(coins) >= count and abs(coins[0][0] - 301) <= 1

        popup = require_frame(rt, ready, "未打开逐份选择")
        if count <= 14:
            return popup
        if not reduced:
            require(rt.move(641, 329), "无法定位逐份列表")
            return require_frame(rt, lambda img: picker_aligned(price_coins(img)), "逐份列表未对齐")
        wheel(rt, 641, 329, 3 * ((count + 13) // 14))

        def at_top(img: Frame) -> bool:
            coins = price_coins(img)
            return len(coins) == 14 and 300 <= coins[0][0] <= 301

        return require_frame(rt, at_top, "逐份列表未回到顶部")

    def close(self, *, confirm: bool) -> Frame:
        rt = self.view
        require(safe_click(rt, 753 if confirm else 521, 544, post_delay=0), "关闭逐份选择失败")
        self.closed = True
        rt.panel = "shop"
        closed = require_frame(rt, lambda img: not picker_open(img) and selected(img, self.slot), "逐份选择未关闭")
        rt.picker_closed = True
        return closed

    def __exit__(self, *_: object) -> None:
        if not self.closed and not self.view.stopped:
            if picker_open(self.view.capture()):
                self.close(confirm=False)
            else:
                self.view.panel = "shop"


def title_line(frame: Frame) -> Frame | None:
    if not np.any(frame[20:29, 60:300, 2] < 150):
        return frame[24:56, 28:327].copy()
    # Wrapped titles use two smaller lines. Join both in reading order; a
    # fragment by itself could identify a different, shorter recipe.
    lines = []
    for y in (20, 35):
        band = frame[y : y + 15, 38:325]
        ink = np.flatnonzero((band[:, :, 2] < 150).any(axis=0))
        if not len(ink) or ink[0] < 4 or ink[-1] + 5 > band.shape[1]:
            return None
        lines.append(band[:, ink[0] - 4 : ink[-1] + 5])
    return np.hstack(lines)


def confident_line(rt: ImageOCR, crop: Frame) -> str:
    hits = recognize_line(rt.context, crop)
    return hits[0][0] if len(hits) == 1 and hits[0][1] >= 0.95 else ""


def read_label(
    rt: ImageOCR, frame: Frame, names: ShopNames
) -> tuple[str, int] | NonDish:
    def detect_title(source: Frame) -> str:
        hits = rt.ocr(frame=source[:60, 20:330].copy(), roi=(0, 0, 310, 60))
        return normalize("".join(hit.text for hit in hits))

    detected = None
    if (title := title_line(frame)) is not None:
        key = normalize(confident_line(rt, title))
        name = names.get(key)
        if isinstance(name, str):
            try:
                # The shorter Chinese “增加 … 力气” line needs less padding.
                # Use the displayed title, since the client and game locales can differ.
                strength = frame[95:124, 96:268] if key.isascii() else frame[97:122, 113:251]
                return name, read_stamina(confident_line(rt, strength.copy()))
            except Unreadable:
                pass
        elif key and name is NonDish.MATERIAL:
            # Ingredients share the Food filter. Skip strength detection only
            # when a separate pass over the entire title agrees on the name.
            detected = detect_title(frame)
            if detected == key:
                return NonDish.MATERIAL

    hits = sorted(
        rt.ocr(frame=frame[:140, :322].copy(), roi=(0, 0, 322, 140)), key=lambda hit: hit.box[1]
    )
    label = "".join(h.text for h in hits if h.box[1] < 57)
    name = names.get(normalize(label))
    if not isinstance(name, str):
        # Short Chinese titles can merge with the divider in the larger crop.
        if detected is None:
            detected = detect_title(frame)
        name = names.get(detected)
        if name is NonDish.MATERIAL and detected and detected == normalize(label):
            return NonDish.MATERIAL
        if not isinstance(name, str):
            raise Unreadable("无法确认料理名称")
    stamina = read_stamina(" ".join(h.text for h in hits))
    return name, stamina


def read_dish(frame: Frame, slot: GridSlot, names: ShopNames) -> Callable[[], tuple[str, int, int, int] | None]:
    """Freeze only the pixels the OCR worker needs before the next capture."""
    return partial(_read_details, label_crop(frame), Stack.capture(frame, slot), names)


def _read_details(frame: Frame, stack: Stack, names: ShopNames) -> tuple[str, int, int, int] | None:
    rt = worker_ocr()
    label = read_label(rt, frame, names)
    if label is NonDish.MATERIAL:
        return None
    name, stamina = label
    count, total = stack_numbers(rt, stack)
    if not count or count > 99 or not stamina:
        raise Unreadable(f"{name} 数量或体力异常")
    return name, stamina, count, total


def wait_for_hover(rt: ShopView, before: Frame, slot: GridSlot) -> Frame:
    if rt.picker_closed:
        # The dialog disappears before inventory buttons accept input. The next
        # icon starts enlarging as soon as the grid receives hover events.
        rt.picker_closed = False
        x, y = slot.cx, slot.cy
        icon = inventory(before)[y - 25 : y + 25, x - 25 : x + 25].copy()
        require(rt.move(x, y), "定位背包格子失败")
        hovered = wait_frame(
            rt, lambda img: cv2.absdiff(icon, inventory(img)[y - 25 : y + 25, x - 25 : x + 25]).mean() > 1.5, 0.3
        )
        return hovered if hovered is not None else rt.capture()
    return before


def market_refusal(rt: ShopView, frame: Frame) -> bool:
    """The shop explicitly refused a crop bought by Today's Greenmarket."""
    return refusal_text(rt, centered(frame)[111:236, 370:910].copy())


def refusal_text(rt: ShopView, toast: Frame) -> bool:
    text = normalize("".join(h.text for h in rt.ocr(frame=toast, roi=(0, 0, 540, 125)) if h.score >= 0.9))
    return ("todaysgreenmarket" in text and "cannotbesold" in text) or (
        "今日菜市" in text and any(word in text for word in ("无法", "不能", "不可", "暂不收购"))
    )


def _slider_reduced(stack: Stack, original: int) -> bool:
    count = stack.quantity(worker_ocr())
    return count is not None and 1 <= count <= min(7, original - 1)


def _matches_selection(stack: Stack | None, count: int, total: int) -> bool:
    if stack is None:
        return False
    rt = worker_ocr()
    try:
        return stack_numbers(rt, stack) == (count, total)
    except Unreadable:
        return False


def details_visible(frame: Frame) -> bool:
    # The shop background can be as bright as the panel. Check its pale
    # left margin, which slides into place only after the title is visible.
    # A white marking on a moving character can cover a small bright patch.
    # The settled panel has a continuous, uniform margin beside the text.
    margin = detail(frame)[250:324, 578:585]
    return bool(margin.min() > 170 and np.ptp(margin[:, :, 1]) < 16)


def opening_details(
    rt: ShopView, worker: Executor, frame: Frame, slot: GridSlot, names: ShopNames
) -> tuple[str, int, int, int] | None:
    # The selected badge may arrive before the detail panel finishes sliding.
    # Retry recognition on a fresh frame without repeating the click.
    def read(img: Frame) -> tuple[str, int, int, int] | None:
        if details_visible(img) and selected(img, slot):
            try:
                return worker.submit(read_dish(img, slot, names)).result()
            except Unreadable:
                pass
        return None

    if details := read(frame):
        return details
    fresh = require_frame(rt, lambda img: details_visible(img) and selected(img, slot), "未显示料理详情")
    return worker.submit(read_dish(fresh, slot, names)).result()


def open_slot(rt: ShopView, slot: GridSlot, cursor: ScanCursor | None) -> tuple[Frame | None, bool, bool]:
    before = cursor.before_click(rt) if cursor else rt.before_selection(slot)
    require(not selected(before, slot), "发现已勾选物品")
    buff, perfect = badges(before, slot)
    before = wait_for_hover(rt, before, slot)
    frame = click_slot(rt, slot, before, cursor)
    return frame, buff, perfect


def preselect(rt: ShopView, slot: GridSlot, names: ShopNames, target: Selection) -> Dish | None:
    frame, buff, perfect = open_slot(rt, slot, None)
    if frame is None:
        return None
    retain = False
    try:
        dish, keep = target.dish, target.keep
        count = len(dish.prices)
        expected = (dish.name, dish.stamina, count, sum(dish.prices))
        changed = "库存属性或价格已变化"
        require((buff, perfect) == (dish.buff, dish.perfect), changed)
        reduced = count - len(keep) + 2 < len(keep)
        # Only opening the picker is speculative. No slider or check changes
        # until the original panel has been recognized and matched.
        adjust_visible = details_visible(frame) and detail(frame)[531, 812, 1] < 110
        if count > 1 and len(keep) < count and not reduced and adjust_visible:
            with pending_read(target.worker, read_dish(frame, slot, names)) as details:
                del frame

                def verify() -> None:
                    require(details.result() == expected, changed)

                closed = select_servings(rt, slot, target, reduced=False, verify=verify)
        else:
            require(opening_details(rt, target.worker, frame, slot, names) == expected, changed)
            del frame
            if len(keep) == count or count == 1:
                retain = len(keep) != count
                return dish
            if reduced:
                # Click the start of the track. Its exact rounded quantity varies
                # by stack and resolution. Verify every checkbox in the picker.
                require(safe_click(rt, 653, 480, post_delay=0), "调整数量失败")
                require_frame(
                    rt, lambda img: target.worker.submit(_slider_reduced, Stack.capture(img, slot), count).result(), "未能缩减勾选数量"
                )
            closed = select_servings(rt, slot, target, reduced=reduced)

        wanted = [p for i, p in enumerate(dish.prices) if i not in keep]
        def checked_stack(img: Frame) -> Stack | None:
            return Stack.capture(img, slot) if selected(img, slot) else None

        matches = partial(_matches_selection, count=len(wanted), total=sum(wanted))

        with pending_read(target.worker, partial(matches, checked_stack(closed))) as verified:
            hovered = wait_for_hover(rt, closed, target.upcoming) if target.upcoming else None
            if not verified.result():
                hovered = require_frame(
                    rt, lambda img: target.worker.submit(matches, checked_stack(img)).result(),
                    f"第 {dish.slot + 1} 格勾选数量或售价与方案不符",
                )
        if target.upcoming and hovered is not None:
            rt.hovered = (target.upcoming, hovered)
        retain = True
        return dish
    finally:
        if not retain and not rt.stopped and rt.panel == "shop":
            require_frame(rt, lambda img: not picker_open(img) and selected(img, slot), "请检查待售列表")
            clear_slot(rt, slot)


def click_slot(rt: ShopView, slot: GridSlot, before: Frame, cursor: ScanCursor | None) -> Frame | None:
    # A rejected crop never acquires a badge. A new toast changes the
    # central text band. Only a positive OCR match may skip the slot.
    band = np.s_[155:190, 520:760]
    background = cursor.toast_background if cursor else None
    cleared = background is None or cv2.absdiff(centered(before)[band], background).mean() < 10
    reference = centered(before)[band].copy() if cleared else background
    assert reference is not None
    old_toast = centered(before)[111:236, 370:910].copy() if cursor and background is None else None
    attempted = False

    def refused(img: Frame) -> bool:
        if not cursor or not cleared or not market_refusal(rt, img):
            return False
        if old_toast is not None and refusal_text(rt, old_toast):
            return False
        cursor.toast_background = reference
        return True

    def responded(img: Frame) -> bool:
        nonlocal attempted, cleared
        if selected(img, slot):
            if cursor:
                cursor.toast_background = None
            return True
        if not cursor or attempted:
            return False
        # Consecutive crops can show exactly the same message. Require
        # the old toast to disappear before accepting another OCR match.
        change = cv2.absdiff(reference, centered(img)[band]).mean()
        if not cleared:
            cleared = change < 10
        elif change > 45:
            attempted = True
            return refused(img)
        return False

    # Scans retry the whole slot after checking the screen and clearing any
    # previous selection. Preselection aborts on errors and must retry here.
    for _ in range(1 if cursor else 2):
        require(safe_click(rt, slot.cx, slot.cy, post_delay=0), "选中失败")
        frame = wait_frame(rt, responded, 0.32)
        if frame is not None:
            if not selected(frame, slot):
                return None
            return frame
    if cursor:
        after = rt.capture()
        # A lingering toast from the previous tile is not a response.
        if not selected(after, slot) and refused(after):
            return None
    raise Unreadable("无法确认选中状态")


def inspect(
    rt: ShopView,
    index: int,
    slot: GridSlot,
    names: ShopNames,
    operation: ScanCursor | Selection,
) -> Dish | None:
    if isinstance(operation, Selection):
        return preselect(rt, slot, names, operation)

    frame, buff, perfect = open_slot(rt, slot, operation)
    if frame is None:
        return None
    if operation.previous:
        reading = operation.focus(rt, slot, read_dish(frame, slot, names))
    else:
        operation.previous = slot
        reading = nullcontext(opening_details(rt, operation.worker, frame, slot, names))
    del frame
    with reading as details:
        if details is None:
            return None
        name, stamina, count, total = details
        prices = [total]
        if count > 1:
            if operation.released is not None:
                # The first frame after cancelling the previous stack may arrive
                # within the same input tick. Cross one more frame before opening
                # the picker so its click does not swallow the cancellation.
                operation.released = None
                rt.capture()
            prices = scan_servings(rt, slot, count, total, operation)
        return Dish(index, name, stamina, buff, perfect, prices)
