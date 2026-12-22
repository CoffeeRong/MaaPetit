"""同步万象收藏: read which items of the album are collected, for the client to save.

Plan: home page → for each section asked for → for each of its tabs → title counts → (skip what
needs no reading) → top to bottom → names. The game is only looked at, scrolled and paged.

Nothing is saved here. The result goes to ``cache/album-sync.json``, which the client reads while
the task runs and matches against its own handbook; ``session`` tells its runs apart.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

from maapetit.agent.file_io import write_json
from maapetit.agent.message_log import write_message
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.next.l3 import ALBUM_SECTIONS, AlbumMacros, AlbumReading, AlbumSection, AlbumTab, AlbumTitle, MacroFailed
from maapetit.agent.runtime_paths import data_directory
from maapetit.agent.task_control import TaskStopped
from maapetit.paths import app_root

STOPPED = "图鉴同步已停止。"
MAX_LINES = 120
TITLE_READS = 5  # readings of a tab's title before its count is given up as unclear
ALL_TABS = tuple(tab.key for section in ALBUM_SECTIONS for tab in section.tabs)


def report_path() -> Path:
    """Where the client looks (``read_album_sync`` in ``account_state.rs``)."""
    return data_directory(app_root()) / "cache" / "album-sync.json"


@dataclass(frozen=True)
class AlbumPlan:
    """What to read. Raises ``ValueError`` from ``parse`` when the parameters make no sense."""

    session: str
    tabs: frozenset[str]
    speed: int = 1  # 0 slowest to 3 fastest
    missing_names: bool = False  # also name what is not collected, where the list shows it (家具, 服饰)
    # Collected and total per tab in the client: a tab whose title says the same is not read.
    known: Mapping[str, tuple[int, int]] = field(default_factory=dict)

    @classmethod
    def parse(cls, params: Mapping[str, Any]) -> "AlbumPlan":
        session = str(params.get("session", ""))
        if not re.fullmatch(r"[a-f0-9]{32}", session):
            raise ValueError("图鉴同步缺少有效的会话编号。")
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
        return cls(session, chosen, max(0, min(3, speed)) if type(speed) is int else 1,
                   params.get("missing_names") is True, known)

    def sections(self) -> list[tuple[AlbumSection, list[AlbumTab]]]:
        picked = ((section, [tab for tab in section.tabs if tab.key in self.tabs]) for section in ALBUM_SECTIONS)
        return [(section, tabs) for section, tabs in picked if tabs]

    def unchanged(self, tab: AlbumTab, title: AlbumTitle) -> bool:
        """Whether the client already has as many. A changed catalog or an unclear title never says so."""
        return title.clear and self.known.get(tab.key) == (title.collected, title.total)


class AlbumReport:
    """The report file. Every note rewrites it, so the client can show progress."""

    def __init__(self, plan: AlbumPlan, macros: AlbumMacros, path: Path | None = None):
        self._session = plan.session
        self._macros = macros
        self._path = path or report_path()
        self._status = "running"
        self._lines: list[str] = []
        self._results: dict[str, dict[str, Any]] = {}
        self._skipped: dict[str, int] = {}

    @property
    def empty(self) -> bool:
        """Whether no tab was read."""
        return not self._results

    def note(self, text: str) -> None:
        self._publish(text, required=False)

    def read(self, tab: AlbumTab, reading: AlbumReading, text: str) -> None:
        result: dict[str, Any] = {"count": reading.count, "names": reading.names}
        if reading.missing is not None and reading.whole:
            result["missing"] = reading.missing
        self._results[tab.key] = result
        self._publish(text, required=True)

    def skip(self, tab: AlbumTab, count: int, text: str) -> None:
        self._skipped[tab.key] = count
        self._publish(text, required=True)

    def finish(self, status: str, text: str) -> None:
        self._status = status
        self._publish(text, required=True)

    def _publish(self, text: str, *, required: bool) -> None:
        self._lines.append(text)
        write_message(f"图鉴同步 · {text}", None)  # kept for the log export even if the client goes away
        try:
            write_json(self._path, {"session": self._session, "status": self._status, "lines": self._lines[-MAX_LINES:],
                                    "results": self._results, "skipped": self._skipped})
        except PermissionError:
            # The client had the file open the whole time: the next note writes it again.
            if required:
                raise


def scan_album(macros: AlbumMacros, plan: AlbumPlan, report: AlbumReport) -> None:
    """Run the plan, one tab after the other. Raises ``MacroFailed``; what was read before stays reported."""
    report.note("正在连接万象收藏…")
    sections = plan.sections()
    left_out: list[str] = []
    for index, (section, tabs) in enumerate(sections):
        macros.open_section(section, report.note)
        for tab in tabs:
            if not _scan_tab(macros, plan, report, tab, plan.missing_names and not section.grouped):
                left_out.append(tab.title)
        if index + 1 < len(sections):
            macros.leave_section()
    if left_out:
        text = f"有分类没有同步，本地进度不变：{'、'.join(left_out)}。可以再同步一次。"
        if report.empty:
            raise MacroFailed(text)
        report.note(text)


def _scan_tab(macros: AlbumMacros, plan: AlbumPlan, report: AlbumReport, tab: AlbumTab, missing_names: bool) -> bool:
    """Read one tab into the report. False when its count stays unclear, or more names were read than
    it says: then nothing is reported, for a count taken for 0 would clear what the user has, and one
    too low would hide a miss."""
    title = macros.open_tab(tab)
    if plan.unchanged(tab, title):
        title = macros.read_title_again()  # nothing is skipped on one reading alone
        if plan.unchanged(tab, title):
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
        report.note(f"{tab.title} · 标题里的收集数量认不清（{title.text}），跳过，本地进度不变")
        return False
    if title.collected == 0 and not missing_names:
        report.read(tab, AlbumReading(0, title.total), f"{tab.title} · 当前未收集，已跳过滚动。")
        return True
    report.note(f"开始扫描 {tab.title} · 已收集 {title.collected}")
    reading = macros.read_tab(plan.speed, report.note, missing_names=missing_names)
    if reading.overcounted:
        report.note(f"{tab.title} · 认出 {len(reading.names)} 件已收集，标题写着 {reading.count} 件，这一栏没有采用，请重新同步")
        return False
    report.read(tab, reading, _summary(tab, reading))
    return True


def _summary(tab: AlbumTab, reading: AlbumReading) -> str:
    read = sum(bool(name) for name in reading.names)
    text = f"{tab.title} · 已缓存识别结果（读出 {read} / 已收集 {len(reading.names)} / 图鉴 {reading.count}）"
    if reading.seen is not None and reading.seen != reading.total:
        text += f"。列表里数到 {reading.seen} 件，标题写着 {reading.total} 件"
    return text


def album_scan_task(macros: AlbumMacros, params: Mapping[str, Any]) -> bool:
    """The task ``maapetit.next.album_scan`` (registered in ``next.wiring``)."""
    try:
        plan = AlbumPlan.parse(params)
    except ValueError as error:
        macros.log(f"图鉴同步未开始：{error}")
        return False
    report = AlbumReport(plan, macros)

    def finish(status: str, text: str) -> None:
        try:
            report.finish(status, text)
        except OSError as error:
            write_message(f"图鉴同步终态写入失败：{error}", None)

    try:
        scan_album(macros, plan, report)
        report.finish("succeeded", "扫描完成，正在匹配手册。")
        return True
    except TaskStopped as error:
        finish("stopped", str(error).strip() or STOPPED)
        raise
    except Exception as error:
        # The client waits for a final state, whatever went wrong (a closed window, a lost connection).
        if not isinstance(error, (GameWindowClosed, MacroFailed)) and _stopped(macros):
            finish("stopped", STOPPED)
            raise TaskStopped(STOPPED) from error
        finish("failed", str(error))
        macros.log(f"图鉴同步失败：{error}")
        return False


def _stopped(macros: AlbumMacros) -> bool:
    try:
        return macros.stopped
    except Exception:  # the connection that would tell is the one that broke
        return False


__all__ = ["ALL_TABS", "AlbumPlan", "AlbumReport", "album_scan_task", "report_path", "scan_album"]
