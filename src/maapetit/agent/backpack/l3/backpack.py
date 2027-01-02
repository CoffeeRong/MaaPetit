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

    total: int
    pending: dict[Place, Frame | None] = field(default_factory=dict)
    examined: int = 0
    recovered: int = 0
    counted: int = 0


class BackpackMacros:
    """L3 for the backpack. Holds only an L2 vision, and the items each tab can show."""

    def __init__(self, bag: BackpackVision, items: Mapping[str, ListedItems]):
        self._bag, self.task = bag, bag.task
        self._items = items

    def read_tab(self, tab: BackpackTab, album: Mapping[str, ItemPicture], opened: Sequence[tuple[str, ItemPicture]],
                 note: Callable[[str], None], *, multi_frame: bool = True,
                 progress: Callable[[BackpackProgress], None] | None = None) -> Covered[BackpackReading]:
        """Open ``tab``, go through its list, then name and count every cell. The ones no
        picture settles are selected, and their names read on their cards.

        ``album``: the pictures the album scan kept, by name. ``opened``: those of cells whose cards
        were read in earlier scans, with their names. Neither is needed (``BackpackNames``)."""
        bag, items = self._bag, self._items[tab.key]

        def each(upward: bool, pages: int) -> None:
            if pages % 3 == 0:
                note(f"{tab.title} · {'回到顶部' if upward else '下翻'} {pages + 1}")

        try:
            seen, opened_now = bag.open_tab(tab, bag.open())
            reader = ListReader(bag, seen, f"背包的「{tab.title}」", opened=opened_now)
            reader.read(each)
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        listed = BackpackCells(reader.rows.views)
        cells = listed.cells()
        known = BackpackNames(items, album, opened, stacks=tab.stacks, versions=tab.versions)
        loose = reader.rows.loose

        def other_views(place: Place) -> Sequence[Frame]:
            return () if place[0] in loose else listed.views(place)

        state = BackpackProgress(len(cells))

        def on_name(place: Place, identified: bool, recovered: bool) -> None:
            state.examined += 1
            state.recovered += int(recovered)
            if not identified:
                state.pending[place] = cells[place]
            if progress and state.examined % READ_STEP == 0:
                progress(state)

        names, guesses = known.name(cells, bag.check, other_views=other_views if multi_frame and tab.stars else None,
                                    on_name=on_name if progress else None)
        reading = BackpackReading(len(cells))
        unsure = {place: cell for place, cell in cells.items() if place not in names}
        if len(unsure) > READ_STEP and not items.ordered:
            note(f"{tab.title} · 有 {len(unsure)} 格要点开读名字，认过一次的下次大多不用再点")
        elif len(unsure) > READ_STEP and not items.complete:
            note(f"{tab.title} · 有 {len(unsure)} 格要点开读名字，先下载图标资源包会快很多")

        def resolved(place: Place) -> None:
            if progress:
                state.pending.pop(place, None)
                progress(state)

        if progress:
            progress(state)
        if unsure:
            names |= self._read_cards(tab, reader, unsure, known, reading.opened, note, resolved)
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
                if index % READ_STEP == 0 and index < state.total:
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

    def _read_cards(self, tab: BackpackTab, reader: ListReader[BackpackRow], unsure: Mapping[Place, Frame],
                    known: BackpackNames, opened: list[tuple[str, ItemPicture]], note: Callable[[str], None],
                    resolved: Callable[[Place], None]) -> dict[Place, str]:
        """Go back up the list from its end and read the names of the ``unsure`` cells on their cards.
        Adds the pictures of the items to know next time to ``opened``. A cell that looks like one
        opened a moment ago is not opened, nor one on a page that cells of the same look leave without a certain place.

        What goes wrong here costs only names: the list has been read, and a cell without a name
        is reported as one."""
        left = dict(unsure)
        names: dict[Place, str] = {}
        tried, unread = 0, UnreadCards()
        try:
            for first, page in reader.back():
                here = [] if first is None else [
                    ((index, column), centre) for index, row in reversed(list(enumerate(page, start=first)))
                    for column, centre in row.centres.items()]
                for place, centre in here:
                    cell = left.pop(place, None)
                    if cell is None:
                        continue
                    name = known.opened_now(cell)
                    if name is None:
                        tried += 1
                        note(f"{tab.title} · 点开读名字 {tried}/{len(unsure)}")
                        name, said = self._read_card(tab, place, centre, cell, known)
                        if unread.enough(name, said, place):
                            raise DetectionFailed("点开物品后读不到名字。")
                        if name is not None and (picture := known.learn(name, cell)) is not None:
                            opened.append((name, picture))
                    if name is not None:
                        names[place] = name
                        resolved(place)
                if not left:
                    break
        except DetectionFailed as error:
            note(f"{tab.title} · 没有点开全部认不准的格子：{error}")
        return names

    def _read_card(self, tab: BackpackTab, place: Place, centre: tuple[int, int], cell: Frame,
                   known: BackpackNames) -> tuple[str | None, str]:
        """Open one cell and read its name on the card, larger and larger until it is known. Also gives
        what the card says, empty when none shows."""
        cards: list[tuple[str, ...]] = []
        for zoom in CARD_ZOOMS:
            cards.append(self._bag.read_card(centre, cell, zoom))
            name = known.on_card(cell, cards[-1])
            if name is not None:
                return name, "、".join(cards[-1])
            if not cards[-1]:
                break
        name, said = known.unlisted(cards), "、".join(cards[-1])
        if name is not None:
            self.task.log(f"{tab.title} · 「{name}」不在程序的物品名单里，按说明里的名字记下")
        else:
            row, column = place
            self.task.log(f"{tab.title}第 {row + 1} 行第 {column + 1} 格点开后没读到认识的名字：{said or '没有文字'}")
        return name, said
