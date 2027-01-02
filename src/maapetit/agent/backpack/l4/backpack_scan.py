"""扫描背包: what is in the backpack and how many, tab by tab, for the client to show and count with.

Plan: see whose backpack it is → open it → for each tab asked for → top to bottom → name the cells by their
pictures and their order → select the ones that could be two items and read their names on the
card → read the numbers. Selecting an item changes nothing in the game.
Nothing is guessed: a cell whose name could not be read either is only counted as not recognised,
and its picture is kept with the diagnostics. The pictures of the selected cells are kept too
(``cache/bag-pictures``), so the next scan knows them. They, the icon pack and what 同步万象收藏 kept
all make for fewer cells to select; the scan runs without any of them.

The result goes to ``cache/bag-scan.json`` (``task_report``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maapetit.agent.backpack.l3.backpack import BackpackItem, BackpackMacros, BackpackProgress, BackpackReading
from maapetit.agent.file_io import file_error_reason
from maapetit.agent.layers.l3.coverage import Covered, Part, Whole
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.layers.l4.task_params import read_session, refuse_unknown
from maapetit.agent.layers.l4.task_report import run_task
from maapetit.agent.message_log import write_message
from maapetit.agent.runtime_paths import cache_path
from maapetit.agent.shared.backpack_tabs import BACKPACK_TABS, BackpackTab
from maapetit.agent.shared.kept_pictures import album_pictures, cards_file, load_pictures, newest, save_pictures
from maapetit.agent.shared.l4.reading import KeptReport
from maapetit.agent.shared.l4.scan_progress import ScanProgress, scan_progress

LABEL = "背包扫描"
KEPT_PICTURES = 4  # of one name: a thing can come in two colours or with marks on it


def report_path() -> Path:
    return cache_path("bag-scan.json")


@dataclass(frozen=True)
class BackpackPlan:
    """What to read. Raises ``ValueError`` from ``parse`` when the parameters make no sense."""

    session: str
    tabs: tuple[BackpackTab, ...]
    multi_frame: bool = True

    @classmethod
    def parse(cls, params: Mapping[str, Any]) -> "BackpackPlan":
        session = read_session(params, LABEL)
        refuse_unknown(params, ("session", "tabs", "multi_frame", "scan_overlay"))
        wanted = params.get("tabs")
        tabs = tuple(tab for tab in BACKPACK_TABS if isinstance(wanted, list) and tab.key in wanted)
        if not tabs:
            raise ValueError("请至少选择一个背包分类。")
        return cls(session, tabs, params.get("multi_frame", True) is True)


class BackpackReport(KeptReport):
    """What the backpack scan reports: the ``account`` it belongs to, and per tab how many cells, how
    many not recognised, and the items in the order of the list. Each has the game's ``id``, unless none of
    our lists has it; ``count`` is null when the number was not certain, and creatures also have their ``stars``."""

    def __init__(self, plan: BackpackPlan, path: Path | None = None):
        super().__init__(LABEL, plan.session, path or report_path())
        self._results: dict[str, dict[str, Any]] = {}

    def found(self) -> dict[str, Any]:
        return {**super().found(), "results": self._results}

    @staticmethod
    def _item(tab: BackpackTab, item: BackpackItem) -> dict[str, Any]:
        entry: dict[str, Any] = {"name": item.name, "count": item.count}
        if item.id is not None:
            entry["id"] = item.id
        if tab.stars:
            entry["stars"] = item.stars
        return entry

    def read(self, tab: BackpackTab, covered: Covered[BackpackReading], text: str) -> None:
        # Nobody knows how many cells there are of a list that was not seen whole.
        reading, cells = (covered.all, covered.all.cells) if isinstance(covered, Whole) else (covered.seen, None)
        self._results[tab.key] = {
            "cells": cells, "unknown": reading.unknown,
            "items": [self._item(tab, item) for item in reading.items],
        }
        self.publish(text, required=True)


def scan_backpack(macros: BackpackMacros, plan: BackpackPlan, report: BackpackReport,
                  show: ScanProgress | None = None) -> None:
    """Run the plan, one tab after the other. Raises ``MacroFailed``; what was read before stays reported."""
    report.settle_account(macros.task, unread="refuse")
    for tab in plan.tabs:
        report.note(f"开始扫描背包的「{tab.title}」")
        opened = load_pictures(cards_file(tab.key))
        title = f"扫描背包 · {tab.title}"
        current: BackpackProgress | None = None

        def update(state: BackpackProgress) -> None:
            nonlocal current
            first = current is None
            current = state
            if show:
                if state.total is None:
                    detail = f"已检查 {state.counted or state.examined} 格"
                elif state.counted:
                    detail = f"已检查 {state.counted}/{state.total} 格"
                elif state.examined < state.total:
                    detail = f"正在识别 {state.examined}/{state.total} 格"
                else:
                    detail = f"已识别 {state.total - len(state.pending)}/{state.total} 格"
                extra = f"复核补回 {state.recovered} 格" if state.recovered else ""
                show.cells(title, detail, state.pending, extra=extra, force=first or state.counted == state.total)

        def note(text: str) -> None:
            report.note(text)
            if show and current is None:
                show(f"扫描背包 · {text}")

        if show:
            show(title + "\n正在读取列表", force=True)
        covered = macros.read_tab(tab, album_pictures(tab.key), opened, note, multi_frame=plan.multi_frame,
                                  progress=update if show and show.enabled else None)
        reading = covered.seen if isinstance(covered, Part) else covered.all
        if reading.opened:
            opened = newest([*opened, *reading.opened], KEPT_PICTURES)
            try:
                save_pictures(cards_file(tab.key), opened, len(opened))
            except OSError as error:  # the counts are what was asked for
                write_message(f"{LABEL} · {tab.title}的格子图标没有存下来：{file_error_reason(error)}。", None)
        text = _summary(tab, reading)
        if isinstance(covered, Part):
            text += "。没能确认这一栏都看全了，没看到的留着以前的数，可以再扫一次"
            macros.task.log(f"{tab.title} · 没能确认都看全了：{covered.missing}")
        report.read(tab, covered, text)


def _summary(tab: BackpackTab, reading: BackpackReading) -> str:
    text = f"{tab.title} · 共 {reading.cells} 格，认出 {len(reading.items)} 格"
    if reading.unknown:
        text += f"，{reading.unknown} 格没认准"
    unread = sum(item.count is None for item in reading.items)
    return text + (f"，{unread} 格的数量没看清" if unread else "")


def backpack_scan_task(macros: BackpackMacros, params: Mapping[str, Any]) -> bool:
    """The task ``maapetit.next.bag_scan`` (registered in ``backpack.wiring``)."""
    try:
        plan = BackpackPlan.parse(params)
    except ValueError as error:
        macros.task.log(f"{LABEL}未开始：{error}")
        return False
    report = BackpackReport(plan)

    def scan() -> str:
        with scan_progress(macros.task, params) as show:
            scan_backpack(macros, plan, report, show)
        return "背包扫描完成。"

    return run_task(macros.task, report, scan)


__all__ = ["BackpackPlan", "BackpackReport", "backpack_scan_task", "report_path", "scan_backpack"]
