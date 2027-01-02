"""L3 macros for the backpack: open it, read one tab from top to bottom, and look up on their cards
the names no picture could settle."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from maapetit.agent.backpack.l2.backpack import BackpackVision
from maapetit.agent.backpack.names import BackpackNames, Place
from maapetit.agent.img_types import Frame
from maapetit.agent.layers.l2.closed_loop import DetectionFailed
from maapetit.agent.layers.l3.cards import UnreadCards
from maapetit.agent.layers.l3.coverage import Covered, ListReader
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.shared.backpack_grid import BackpackCells, BackpackRow, for_neighbor
from maapetit.agent.shared.backpack_tabs import BackpackTab
from maapetit.agent.shared.item_cell import stars_across
from maapetit.agent.shared.item_lists import NEIGHBOR_VERSION, ListedItems
from maapetit.agent.shared.item_pictures import cell_disc
from maapetit.agent.shared.kept_pictures import ItemPicture
from maapetit.agent.shared.l2.backpack_panel import TabChanged

READ_STEP = 20  # cells between two progress notes
CARD_ZOOMS = (2.0, 3.0, 4.0)  # tried in turn until the card shows a known name


@dataclass(frozen=True)
class BackpackItem:
    name: str
    count: int | None  # None when the number was not certain
    stars: int = 0     # of a creature; 0 when the tab shows none
    id: int | None = None  # the game's; None for goods no table here lists


@dataclass
class BackpackReading:
    """One tab, read. Cells whose item stayed uncertain are only counted."""

    cells: int
    items: list[BackpackItem] = field(default_factory=list)
    unknown: int = 0
    opened: list[tuple[str, ItemPicture]] = field(default_factory=list)  # cells whose names were read on their cards


@dataclass
class BackpackProgress:
    """A live view of one tab for the caller. A position appears once even if several fields are unclear."""

    total: int | None
    pending: dict[Place, Frame | None] = field(default_factory=dict)
    examined: int = 0
    recovered: int = 0
    counted: int = 0


@dataclass
class _Cards:
    """For one tab, including any return trip. Only actual card reads can teach a new picture."""

    bag: BackpackVision
    tab: BackpackTab
    known: BackpackNames
    note: Callable[[str], None]
    tried: set[Place] = field(default_factory=set)
    read: dict[Place, tuple[str, Frame]] = field(default_factory=dict)
    learned: dict[Place, tuple[str, ItemPicture]] = field(default_factory=dict)
    unread: UnreadCards = field(default_factory=UnreadCards)
    stopped: bool = False

    def remember(self, place: Place, name: str, cell: Frame) -> None:
        self.read[place] = name, cell
        if (picture := self.known.learn(name, cell)) is not None:
            self.learned[place] = name, picture

    def reconcile(self, loose: frozenset[int]) -> None:
        """A later join may disprove a tentative row. Do not reuse its card, even for other stacks."""
        if any(row in loose for row, _ in self.read):
            self.known.reset_learned()
            self.learned.clear()
            for place, (name, cell) in list(self.read.items()):
                if place[0] in loose:
                    del self.read[place]
                else:
                    self.remember(place, name, cell)

    def identify(self, place: Place, centre: tuple[int, int], cell: Frame) -> str | None:
        """The one card policy shared by forward and backward walks."""
        if cached := self.known.opened_now(cell):
            return cached
        if self.stopped or place in self.tried:
            return None
        self.tried.add(place)
        if len(self.tried) == 1 or len(self.tried) % READ_STEP == 0:
            self.note(f"{self.tab.title} · 点开读名字 {len(self.tried)}")
        name, said = self._read_card(place, centre, cell)
        if self.unread.enough(name, said, place):
            self.stopped = True
            self.note(f"{self.tab.title} · 点开物品后读不到名字，后面不再点开。")
        if name:
            self.remember(place, name, cell)
        return name

    def _read_card(self, place: Place, centre: tuple[int, int], cell: Frame) -> tuple[str | None, str]:
        """Open one cell and read its name on the card, larger and larger until it is known. Also gives
        what the card says, empty when none shows."""
        cards: list[tuple[str, ...]] = []
        for zoom in CARD_ZOOMS:
            cards.append(self.bag.read_card(centre, cell, zoom))
            name = self.known.on_card(cell, cards[-1])
            if name is not None:
                return name, "、".join(cards[-1])
            if not cards[-1]:
                break
        name, said = self.known.unlisted(cards), "、".join(cards[-1])
        if name is not None:
            self.bag.task.log(f"{self.tab.title} · 「{name}」不在程序的物品名单里，按说明里的名字记下")
        else:
            row, column = place
            self.bag.task.log(f"{self.tab.title}第 {row + 1} 行第 {column + 1} 格点开后没读到认识的名字：{said or '没有文字'}")
        return name, said


class BackpackMacros:
    """L3 for the backpack. Holds only an L2 vision, and the items each tab can show."""

    def __init__(self, bag: BackpackVision, items: Mapping[str, ListedItems]):
        self._bag, self.task = bag, bag.task
        self._items = items

    def read_tab(self, tab: BackpackTab, album: Mapping[str, ItemPicture], opened: Sequence[tuple[str, ItemPicture]],
                 note: Callable[[str], None], *, multi_frame: bool = True,
                 progress: Callable[[BackpackProgress], None] | None = None) -> Covered[BackpackReading]:
        """Read one tab. Unordered goods can be named on the way down. Final identity,
        quantity and stars depend on the joined list, even after a card confirmed a name.

        ``album``: the pictures the album scan kept, by name. ``opened``: those of cells whose cards
        were read in earlier scans, with their names. Neither is needed (``BackpackNames``)."""
        bag, items = self._bag, self._items[tab.key]
        known = BackpackNames(items, album, opened, stacks=tab.stacks, versions=tab.versions)
        cards = _Cards(bag, tab, known, note)

        def each(upward: bool, pages: int) -> None:
            if pages % 3 == 0:
                note(f"{tab.title} · {'回到顶部' if upward else '下翻'} {pages + 1}")

        try:
            seen, opened_now = bag.open_tab(tab, bag.open())
            reader = ListReader(bag, seen, f"背包的「{tab.title}」", opened=opened_now)
            if items.ordered:
                # Furniture and clothing are disambiguated by the order of the entire tab.
                reader.read(each)
            else:
                self._on_the_way(reader, cards, multi_frame and tab.stars, progress)
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        listed = BackpackCells(reader.rows.views)
        cells = listed.cells()
        loose = reader.rows.loose
        cards.reconcile(loose)

        def other_views(place: Place) -> Sequence[Frame]:
            return () if place[0] in loose else listed.views(place)

        state = BackpackProgress(len(cells) if reader.walked.missing is None else None)

        def on_name(place: Place, identified: bool, recovered: bool) -> None:
            state.examined += 1
            state.recovered += int(recovered)
            if not identified and place not in cards.read:
                state.pending[place] = cells[place]
            if progress and items.ordered and state.examined % READ_STEP == 0:
                progress(state)

        names, guesses = known.name(cells, bag.check, other_views=other_views if multi_frame and tab.stars else None,
                                    on_name=on_name if progress else None)
        reading = BackpackReading(len(cells))
        for place, (name, _) in cards.read.items():
            names[place] = name
        unsure: dict[Place, Frame] = {}
        for place, cell in cells.items():
            if place in names or place in cards.tried or place[0] in loose:
                continue
            if (cached := known.opened_now(cell)) is not None:
                names[place] = cached
                state.pending.pop(place, None)
            elif not cards.stopped:
                unsure[place] = cell
        if len(unsure) > READ_STEP and not items.ordered:
            note(f"{tab.title} · 有 {len(unsure)} 格要点开读名字，认过一次的下次大多不用再点")
        elif len(unsure) > READ_STEP and not items.complete:
            note(f"{tab.title} · 有 {len(unsure)} 格要点开读名字，先下载图标资源包会快很多")

        if progress:
            progress(state)
        if unsure:
            self._read_cards(reader, unsure, cards, names, state, progress)
        reading.opened.extend(cards.learned.values())
        uncounted = {}
        for index, (place, cell) in enumerate(cells.items(), start=1):
            bag.check()
            if index % READ_STEP == 0:
                note(f"{tab.title} · 正在读数量 {index}/{len(cells)}")
            if place not in names:
                continue
            # Without stacks every piece has a cell of its own, and no number.
            views = listed.views(place) if tab.stacks or tab.stars else []
            count = bag.count(cell, views) if tab.stacks else 1
            if place[0] in loose:
                count = None
            if count is None:
                uncounted[place] = names[place]
            quality, *_ = cell_disc(cell)
            number = items.number(names[place], quality)
            if number is not None and tab.versions and for_neighbor(cell):
                number += NEIGHBOR_VERSION
            stars = stars_across(views if multi_frame and place[0] not in loose else [cell]) if tab.stars else 0
            reading.items.append(BackpackItem(names[place], count, stars, number))
            if progress:
                state.counted = index
                if count is None or (tab.stars and not stars):
                    state.pending[place] = cell
                if index % READ_STEP == 0 and index < len(cells):
                    progress(state)
        if progress:
            state.counted = len(cells)
            progress(state)
        bag.check()
        unnamed = {place: guesses[place] for place in cells if place not in names}
        reading.unknown = len(unnamed)
        self._keep(tab, "背包里没认准的格子", "guesses", cells, unnamed)
        self._keep(tab, "背包里没看清数量的格子", "names", cells, uncounted)
        return reader.of(reading)

    def _keep(self, tab: BackpackTab, reason: str, what: str, cells: Mapping[Place, Frame], about: Mapping[Place, str]) -> None:
        """Keep the pictures of the cells ``about`` tells something of, for a later look at them."""
        if about:
            number = {place: index for index, place in enumerate(cells, start=1)}
            self._bag.keep_cells(reason, [cells[place] for place in about], {
                "tab": tab.key, "cells": len(cells), what: [f"{number[place]}: {text}" for place, text in about.items()]})

    def _on_the_way(self, reader: ListReader[BackpackRow], cards: _Cards, recheck: bool,
                    progress: Callable[[BackpackProgress], None] | None) -> None:
        """Unordered goods. Only visit new positions and those awaiting another creature picture."""
        state = BackpackProgress(None)
        seen: set[Place] = set()
        waiting: set[Place] = set()
        for page_no, _ in enumerate(reader.pages(fail_on_gap=True), start=1):
            if page_no % 3 == 1:
                cards.note(f"{cards.tab.title} · 正在识别第 {page_no} 屏")
            listed = BackpackCells(reader.rows.views)
            loose = reader.rows.loose
            before = len(cards.tried)
            for row in reader.page:
                index = reader.rows.at(row.y)
                if index is None or index < 0 or index in loose:
                    continue
                for column, cell in row.cells.items():
                    place = index, column
                    if place in seen and place not in waiting:
                        continue
                    self._bag.check()
                    seen.add(place)
                    state.examined = len(seen)
                    views = listed.views(place) if recheck else ()
                    first = views[0] if views else cell
                    result = cards.known.single(place, first, views, self._bag.check)
                    waiting.discard(place)
                    if result.name:
                        state.recovered += int(result.checked)
                        state.pending.pop(place, None)
                    elif (recheck and result.wait) or len(row.cells) == 1:
                        # Do not hide a row's only detectable disc with a selection ring
                        # while the reader still needs it to prove the end of the list.
                        waiting.add(place)
                        state.pending[place] = first
                    else:
                        state.pending[place] = first
                        if progress:
                            progress(state)
                        if cards.identify(place, row.centres[column], cell):
                            state.pending.pop(place, None)
                    if progress and (not result.name or state.examined % READ_STEP == 0):
                        progress(state)
            if progress:
                progress(state)
            if len(cards.tried) != before:
                # Refresh only the basis for the next input. The ring on the selected
                # cell can hide both the number and its stars in a refreshed view.
                reader.seen = self._bag.after_cards(reader.page)

    def _read_cards(self, reader: ListReader[BackpackRow], unsure: dict[Place, Frame], cards: _Cards,
                    names: dict[Place, str],
                    state: BackpackProgress, progress: Callable[[BackpackProgress], None] | None) -> None:
        """Return only for remaining candidates, using the proven page offset even when a row is missing."""
        try:
            for first, page in reader.back():
                if first is None:
                    continue
                for offset, row in reversed(self._bag.numbered(page).items()):
                    for column, centre in row.centres.items():
                        place = first + offset, column
                        if (cell := unsure.pop(place, None)) is None:
                            continue
                        if name := cards.identify(place, centre, cell):
                            names[place] = name
                            state.pending.pop(place, None)
                            if progress:
                                progress(state)
                        if cards.stopped or not unsure:
                            return
        except TabChanged as error:
            raise MacroFailed(str(error)) from error
        except DetectionFailed as error:
            cards.note(f"{cards.tab.title} · 没有点开全部认不准的格子：{error}")
