"""同步万象收藏: read which items of the album are collected, for the client to save.

Plan: see whose album it is → home page → for each section asked for → for each of its tabs → title counts →
(skip what needs no reading) → top to bottom → names. The game is only looked at, scrolled and paged.

The result goes to ``cache/album-sync.json`` (``task_report``), and the client matches it against
its own handbook. Unlisted names may carry a small cell preview in the report.
Only the backpack pictures of 家具 and 服饰 are kept separately, in ``cache/album-pictures``: the
backpack scan (``backpack_scan``) names items by them.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from maapetit.agent.album.l3.album import (
    ALBUM_SECTIONS,
    CREATURE_TABS,
    AlbumMacros,
    AlbumReading,
    AlbumSection,
    AlbumTab,
    AlbumTitle,
)
from maapetit.agent.album.pictures import review_jpeg
from maapetit.agent.file_io import file_error_reason
from maapetit.agent.img_types import Frame
from maapetit.agent.layers.l3.coverage import Covered, Part, Whole
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.layers.l4.task_params import read_session, refuse_unknown
from maapetit.agent.layers.l4.task_report import run_task
from maapetit.agent.message_log import write_message
from maapetit.agent.runtime_paths import cache_path
from maapetit.agent.shared.current_account import RunAccount
from maapetit.agent.shared.kept_pictures import album_file, pictures_for, save_pictures
from maapetit.agent.shared.l4.reading import AccountReport
from maapetit.agent.shared.l4.scan_progress import ScanProgress, scan_progress
from maapetit.agent.task_control import TaskStopped

MAX_PREVIEWS = 32  # per tab, even when nothing was recognized
MAX_PREVIEW_BYTES = 24 * 1024
MAX_ENCODED_PREVIEWS = 3 * 1024 * 1024  # reserve 1 MiB for names and logs in the host’s 4 MiB report
NameList = Callable[[str], frozenset[str]]
LABEL = "图鉴同步"
TITLE_READS = 5  # readings of a tab's title before its count is given up as unclear
ALL_TABS = tuple(tab.key for section in ALBUM_SECTIONS for tab in section.tabs)


def report_path() -> Path:
    return cache_path("album-sync.json")


@dataclass(frozen=True)
class AlbumPlan:
    """What to read. Raises ``ValueError`` from ``parse`` when the parameters make no sense."""

    session: str
    tabs: frozenset[str]
    speed: int = 1  # 0 slowest to 3 fastest
    # Collected and total per tab in the client: a tab whose title says the same is not read.
    known: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    multi_frame: bool = True

    @classmethod
    def parse(cls, params: Mapping[str, Any]) -> "AlbumPlan":
        session = read_session(params, LABEL)
        refuse_unknown(params, ("session", "tabs", "speed", "known_counts", "multi_frame", "scan_overlay"))
        tabs = params.get("tabs")
        chosen = frozenset(tabs if isinstance(tabs, list) else ()) & frozenset(ALL_TABS)
        if not chosen:
            raise ValueError("请至少选择一个万象收藏分类。")
        speed = params.get("speed")
        known: dict[str, tuple[int, int]] = {}
        counts = params.get("known_counts")
        for tab, value in (counts if isinstance(counts, dict) else {}).items():
            owned, total = (value.get("owned"), value.get("total")) if isinstance(value, dict) else (None, None)
            if type(owned) is int and type(total) is int and 0 <= owned <= total and total > 0:
                known[tab] = owned, total
        return cls(session, chosen, max(0, min(3, speed)) if type(speed) is int else 1, known, params.get("multi_frame", True) is True)

    def sections(self) -> list[tuple[AlbumSection, list[AlbumTab]]]:
        picked = ((section, [tab for tab in section.tabs if tab.key in self.tabs]) for section in ALBUM_SECTIONS)
        return [(section, tabs) for section, tabs in picked if tabs]

    def unchanged(self, tab: AlbumTab, title: AlbumTitle) -> bool:
        """Whether the client already has as many. A changed catalog or an unclear title never says so."""
        return title.clear and self.known.get(tab.key) == (title.collected, title.total)


class AlbumReport(AccountReport):
    """What the album scan reports: whose album it is, as far as could be told; names per tab, with the counts of its
    title; and the tabs it skipped."""

    def __init__(self, plan: AlbumPlan, path: Path | None = None, *, listed: NameList | None = None):
        self._listed = listed
        self._catalog: dict[str, frozenset[str] | None] = {}
        self._preview_budget = MAX_ENCODED_PREVIEWS
        super().__init__(LABEL, plan.session, path or report_path())
        self._results: dict[str, dict[str, Any]] = {}
        self._skipped: dict[str, int] = {}

    @property
    def empty(self) -> bool:
        """Whether no tab was read."""
        return not self._results

    def certain(self, whose: RunAccount) -> bool:
        """An account that was only assumed, or may have been misread, gets nothing before the client has asked, and nothing is
        taken off it. The one the client treats as current is certain once a page shows it. For another one a second page has to
        show it as well: the pages of the album stand still, so that two looks at one of them see one picture."""
        return whose.confirmed or whose.as_expected

    def without_uid(self) -> str:
        return "扫描时还会再看，认不准是谁的就先不存，在页面里问。"

    def found(self) -> dict[str, Any]:
        return {**super().found(), "results": self._results, "skipped": self._skipped}

    def read(self, tab: AlbumTab, covered: Covered[AlbumReading], text: str) -> None:
        """``whole`` goes with the names: whether all that is collected was read the client could only guess from how many there are."""
        reading, whole = (covered.seen, False) if isinstance(covered, Part) else (covered.all, True)
        self._results[tab.key] = {"count": reading.count, "total": reading.total, "names": reading.names, "whole": whole}
        if tab.key in CREATURE_TABS:
            self._results[tab.key]["radiant_indices"] = reading.radiant_indices
        images = self._previews(tab, reading)
        if images:
            self._results[tab.key]["review_images"] = images
        self.publish(text, required=True)

    def catalog(self, key: str) -> frozenset[str] | None:
        """Look up the optional name list once for both live progress and the final review."""
        if self._listed is None:
            return None
        if key not in self._catalog:
            try:
                self._catalog[key] = self._listed(key)
            except TaskStopped:
                raise
            except (OSError, ValueError, KeyError, TypeError):
                self._catalog[key] = None
        return self._catalog[key]

    def _previews(self, tab: AlbumTab, reading: AlbumReading) -> dict[str, str]:
        if not reading.cells or (known := self.catalog(tab.key)) is None:
            return {}
        images: dict[str, str] = {}
        for index, cell in reading.cells.items():
            name = reading.names[index]
            if not name or name in known:
                continue
            jpeg = review_jpeg(cell)
            if jpeg and len(jpeg) <= MAX_PREVIEW_BYTES:
                encoded = base64.b64encode(jpeg).decode("ascii")
                if len(encoded) > self._preview_budget:
                    break
                self._preview_budget -= len(encoded)
                images[str(index)] = encoded
                if len(images) == MAX_PREVIEWS:
                    break
        return images

    def skip(self, tab: AlbumTab, count: int, text: str) -> None:
        self._skipped[tab.key] = count
        self.publish(text, required=True)


def scan_album(macros: AlbumMacros, plan: AlbumPlan, report: AlbumReport,
               show: ScanProgress | None = None) -> None:
    """Run the plan, one tab after the other. Raises ``MacroFailed``; what was read before stays reported."""
    report.note("正在连接万象收藏…")
    if show:
        show("同步万象收藏 · 正在连接")
    report.settle_account(macros.task, unread="nobody")  # it could be any of several accounts: the client asks before it saves
    sections = plan.sections()
    left_out: list[str] = []
    for index, (section, tabs) in enumerate(sections):
        macros.open_section(section, report.note)
        for tab in tabs:
            if not _scan_tab(macros, plan, report, section, tab, show):
                left_out.append(tab.title)
            if not report.account_certain:
                report.look_again()  # at the end of the list of this tab no item stands behind the UID
        if index + 1 < len(sections):
            macros.leave_section()
    if not report.account_certain and not report.empty:
        report.note("没有认准右下角的 UID，这次只补充，不列出该取消的标记。")
    if left_out:
        text = f"有分类没有同步，本地进度不变：{'、'.join(left_out)}。可以再同步一次。"
        if report.empty:
            raise MacroFailed(text)
        report.note(text)


def _scan_tab(macros: AlbumMacros, plan: AlbumPlan, report: AlbumReport, section: AlbumSection, tab: AlbumTab,
              show: ScanProgress | None = None) -> bool:
    """Read one tab into the report. False when its count stays unclear, or more names were read than
    it says: then nothing is reported, for a count taken for 0 would clear what the user has, and one
    too low would hide a miss."""
    heading = f"同步万象收藏 · {tab.title}"
    if show:
        show(heading + "\n正在核对收集数量", force=True)
    title = macros.open_tab(tab)
    if plan.unchanged(tab, title) and (section.grouped or pictures_for(album_file(tab.key)) == title.collected):
        title = macros.read_title_again()  # nothing is skipped on one reading alone
        if plan.unchanged(tab, title):
            if show:
                show(heading + "\n数量未变，已跳过", force=True)
            report.skip(tab, title.collected, f"{tab.title} · 游戏与本地均为 {title.collected}，跳过滚动扫描")
            return True
    nothing_of: int | None = None  # the total, when the reading before was a clear 0
    for _ in range(TITLE_READS):
        if title.clear and (title.collected > 0 or title.total == nothing_of):
            break
        # A digit may have been missed: 0 counts only when read twice in a row, of the same total.
        nothing_of = title.total if title.clear else None
        title = macros.read_title_again()
    else:
        if show:
            show(heading + "\n收集数量未读清，已跳过", force=True)
        report.note(f"{tab.title} · 标题里的收集数量认不清（{title.text}），跳过，本地进度不变")
        return False
    if title.collected == 0:
        if show:
            show(heading + "\n当前未收集，已跳过", force=True)
        report.read(tab, Whole(AlbumReading(0, title.total)), f"{tab.title} · 当前未收集，已跳过滚动。")
        return True
    report.note(f"开始扫描 {tab.title} · 已收集 {title.collected}")
    pending: dict[int, Frame | None] = {}
    seen = radiant = 0

    def note(text: str) -> None:
        report.note(text)
        if show and not seen:
            show(f"同步万象收藏 · {text}")

    def each(name: str, icon: Frame | None, badge: bool) -> None:
        nonlocal seen, radiant
        if not show:
            return
        seen += 1
        known = report.catalog(tab.key) if name and icon is not None else None
        if not name or (known is not None and name not in known):
            pending[seen] = icon
        if name and badge:
            radiant += 1
        detail = f"已检查 {seen}/{title.collected} 格"
        extra = f"读到 MAX {radiant} 格" if tab.key in CREATURE_TABS else ""
        show.cells(heading, detail, pending, extra=extra, force=seen == title.collected)

    covered = macros.read_tab(plan.speed, note, multi_frame=plan.multi_frame, progress=each if show and show.enabled else None)
    reading = covered.seen if isinstance(covered, Part) else covered.all
    if reading.overcounted:
        report.note(f"{tab.title} · 认出 {len(reading.names)} 件已收集，标题写着 {reading.count} 件，这一栏没有采用，请重新同步")
        return False
    if reading.pictures:
        try:
            save_pictures(album_file(tab.key), reading.pictures.items(), reading.count)
        except OSError as error:  # the names are what was asked for
            write_message(f"{LABEL} · {tab.title}的图标没有存下来：{file_error_reason(error)}。", None)
    report.read(tab, covered, _summary(tab, covered))
    return True


def _summary(tab: AlbumTab, covered: Covered[AlbumReading]) -> str:
    reading, missing = (covered.seen, f"。{covered.missing}") if isinstance(covered, Part) else (covered.all, "")
    read = sum(bool(name) for name in reading.names)
    return f"{tab.title} · 已缓存识别结果（读出 {read} / 已收集 {len(reading.names)} / 图鉴 {reading.count}）{missing}"


def album_scan_task(macros: AlbumMacros, params: Mapping[str, Any], *, listed: NameList | None = None) -> bool:
    """The task ``maapetit.next.album_scan`` (registered in ``album.wiring``)."""
    try:
        plan = AlbumPlan.parse(params)
    except ValueError as error:
        macros.task.log(f"{LABEL}未开始：{error}")
        return False
    report = AlbumReport(plan, listed=listed)

    def scan() -> str:
        with scan_progress(macros.task, params) as show:
            scan_album(macros, plan, report, show)
        return "扫描完成，正在匹配手册。"

    return run_task(macros.task, report, scan)


__all__ = ["ALL_TABS", "AlbumPlan", "AlbumReport", "album_scan_task", "report_path", "scan_album"]
