"""L3 macros for 万象收藏: reach a section, open its tabs, and read one tab's list from top to bottom."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from maapetit.agent.next.l2 import (
    ALBUM_SECTIONS,
    GROUPED_PACES,
    PLAIN_PACES,
    AlbumSection,
    AlbumStrip,
    AlbumTab,
    AlbumTitle,
    AlbumVision,
    DetectionFailed,
    Observation,
    album_items,
)

from .cooking import MacroFailed

__all__ = ["ALBUM_SECTIONS", "AlbumMacros", "AlbumReading", "AlbumSection", "AlbumTab", "AlbumTitle"]

MAX_DRAGS = 100
END_REPEATS = 3  # drags in a row that move nothing: the end of the list
END_PULLS = 3    # tries to show a last row that rests under the foot of the page
READ_STEP = 10   # names between two progress notes


@dataclass
class AlbumReading:
    """One tab, read: the names of its collected items as the game shows them."""

    count: int  # collected, from the title
    total: int
    names: list[str] = field(default_factory=list)
    missing: list[str] | None = None  # names of the items not collected; None when they were not read
    seen: int | None = None  # every item in the list, collected or not; None when the list hides them

    @property
    def whole(self) -> bool:
        """Every item was seen, and as many are collected as the title says. Only then is an item
        that reads as not collected certain not to be."""
        return self.seen == self.total and len(self.names) == self.count

    @property
    def overcounted(self) -> bool:
        """More items read as collected than the title says: some of them are not, and nothing
        tells which."""
        return self.seen is not None and len(self.names) > self.count


@dataclass(frozen=True)
class _Page:
    section: AlbumSection
    tab: AlbumTab | None
    observation: Observation
    title: AlbumTitle


class AlbumMacros:
    """L3 for 万象收藏. Holds only an L2 vision, and the page it last saw."""

    def __init__(self, album: AlbumVision):
        self._album = album
        self._page: _Page | None = None
        self._slower = 0  # how far the pace was lowered because the list would not stand still

    # ── passthroughs for the layer above ────────────────────────────────
    @property
    def stopped(self) -> bool:
        return self._album.stopped

    def log(self, text: str) -> None:
        self._album.log(text)

    # ── macros ──────────────────────────────────────────────────────────
    def open_section(self, section: AlbumSection, note: Callable[[str], None]) -> None:
        """From the home page, or a page of the album, into ``section``."""
        album = self._album
        try:
            home, observation = album.find_home()
            if not home:
                if not album.is_subpage(observation):
                    raise MacroFailed("请在游戏中打开万象收藏首页，保持默认分组。")
                note("当前位于图鉴子页，正在返回万象收藏首页…")
                observation = album.leave_page(observation)
            self._page = _Page(section, None, *album.open_section(section, observation))
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error

    def leave_section(self) -> None:
        if self._page is None:
            return
        try:
            self._album.leave_page(self._page.observation)
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        self._page = None

    def open_tab(self, tab: AlbumTab) -> AlbumTitle:
        """Open a tab of the open section and return its title."""
        page = self._open_page()
        try:
            observation, title = self._album.open_tab(page.section, tab, page.observation, page.title)
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        self._page = _Page(page.section, tab, observation, title)
        return title

    def read_title_again(self) -> AlbumTitle:
        """The open tab's title from a fresh picture, before something is decided from its count."""
        page = self._open_page()
        assert page.tab is not None
        self._album.wait(0.25)  # what was over the count may be gone by then
        try:
            observation, title = self._album.find_title((page.tab.title,))
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        self._page = _Page(page.section, page.tab, observation, title)
        return title

    def read_tab(self, speed: int, note: Callable[[str], None], *, missing_names: bool = False) -> AlbumReading:
        """Read the open tab: to its top, down to its end joining the pages, then every name.

        ``missing_names`` also reads the names of the items not collected, where the list shows them."""
        page = self._open_page()
        assert page.tab is not None
        section, tab = page.section, page.tab
        try:
            self._walk(speed, note, None)
            strip = AlbumStrip(self._album.picture(self._open_page().observation))
            pages = self._walk(speed, note, strip)
            note(f"{tab.title} · 已截取 {pages} 屏，正在识别")
            items = album_items(strip.image(), tab.key)
            for _ in range(END_PULLS):
                if section.grouped or len(items) >= page.title.total:
                    break
                rested = self._album.pull_past_end(section, self._open_page().observation, strip)
                self._page = _Page(section, tab, rested, page.title)
                items = album_items(strip.image(), tab.key)
            del strip
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        reading = AlbumReading(page.title.collected, page.title.total, missing=[] if missing_names else None,
                               seen=None if section.grouped else len(items))
        wanted = [item for item in items if item.collected or missing_names]
        for index, item in enumerate(wanted, start=1):
            self._album.check()
            name = self._album.read_name(tab.key, item, page.observation.scales)
            if item.collected:
                reading.names.append(name)
            elif reading.missing is not None:
                reading.missing.append(name)
            if index % READ_STEP == 0:
                note(f"{tab.title} · 正在识别 {index}/{len(wanted)}")
        self._album.check()
        return reading

    def _open_page(self) -> _Page:
        if self._page is None:
            raise MacroFailed("还没有打开万象收藏的分类。")
        return self._page

    def _walk(self, speed: int, note: Callable[[str], None], strip: AlbumStrip | None) -> int:
        """Drag the list to its top, or with ``strip`` to its end, adding every new page to it.
        Returns how many pages were seen. An end is three drags in a row that move nothing."""
        album = self._album
        page = self._open_page()
        assert page.tab is not None
        section, tab, latest = page.section, page.tab, page.observation
        paces = GROUPED_PACES if section.grouped else PLAIN_PACES
        way = "回到顶部" if strip is None else "下滑"
        still = 0
        pages = 1
        for step in range(MAX_DRAGS):
            pace = paces[max(0, min(len(paces) - 1, speed) - self._slower)]
            album.scroll(section, latest, pace, upward=strip is None)
            current, restless = album.settle()
            if restless and strip is not None and speed - self._slower > 0:
                self._slower += 1
                note("检测到持续滚动，已自动降低速度。")
            if not album.same_title(page.observation, current):
                # A popup, or another page: go on only when the same tab still shows.
                current, title = album.find_title((tab.title,))
                page = _Page(section, tab, current, title)
            if album.moved(latest, current):
                still = 0
                pages += 1
                if strip is not None:
                    strip.add(album.picture(current))
            else:
                still += 1
            latest = current
            if still == END_REPEATS:
                self._page = _Page(section, tab, latest, page.title)
                return pages
            if step % 4 == 0:
                note(f"{tab.title} · {way} {step + 1}")
        raise MacroFailed(f"「{tab.title}」未找到列表边界。")
