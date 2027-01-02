"""The names of the cells of one backpack tab, from all there is to tell them.

- ``item_matching``: the icons, and for 家具 and 服装 the place in the list, too.
- ``seen_cells``: cells of other goods whose cards were read before. Where these say something else than
  the icons do, the card has to decide.
- ``item_names``: the card of a cell, for what the pictures leave open.

服装 can hold two versions of an outfit, the player's own and the one for neighbors
(``backpack_grid.for_neighbor``). The list has the latter after all others of the same quality, so they
are named on their own: among the rest they would stand out of their place.

Icons, the pictures the album scan kept and those of opened cells are all used when they are there; none
of them is needed. A cell gets a name only when that is certain.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from maapetit.agent.img_types import Frame
from maapetit.agent.shared.backpack_grid import for_neighbor
from maapetit.agent.shared.item_lists import ListedItems
from maapetit.agent.shared.item_matching import MIN_MARGIN, MIN_SCORE, RIVAL_SCORE, ItemMatcher, Look, Match
from maapetit.agent.shared.item_names import name_on_card, unlisted_name
from maapetit.agent.shared.item_pictures import cell_disc, cell_picture
from maapetit.agent.shared.kept_pictures import ItemPicture
from maapetit.agent.shared.scan_views import record
from maapetit.agent.shared.seen_cells import SeenCells

Place = tuple[int, int]  # row and column in the list


class BackpackNames:
    """Names the cells of one tab, which can hold ``items``.

    ``album``: the pictures the album scan kept, by the name read there. ``opened``: those of cells
    whose cards were read in earlier scans, with their names. ``stacks``: as for ``ItemMatcher``.
    ``versions``: the tab can hold the version for neighbors of an item, too."""

    def __init__(self, items: ListedItems, album: Mapping[str, ItemPicture],
                 opened: Sequence[tuple[str, ItemPicture]], *, stacks: bool, versions: bool = False):
        self._items = items
        self._versions = versions
        # What may be known by its look: not an item that shares it with others, nor one the lists do not
        # have, of which nobody knows whether it does.
        self._by_look = frozenset(items.names) - items.shared
        if items.ordered:
            self._matcher, before = ItemMatcher(items, album, opened, stacks=stacks), []
        else:  # a picture taken in the game is not compared with the icons, but has to look the same
            self._matcher = ItemMatcher(items, {}, stacks=stacks)
            before = [(name, picture) for name, picture in opened if name in self._by_look]
        self._before = SeenCells(before)
        self._now = SeenCells()

    def name(self, cells: Mapping[Place, Frame], check: Callable[[], None], *,
             other_views: Callable[[Place], Sequence[Frame]] | None = None,
             on_name: Callable[[Place, bool, bool], None] | None = None) -> tuple[dict[Place, str], dict[Place, str]]:
        """The names of the cells that are certain, and for the others the best guess with its score
        and margin. ``cells`` is the whole list, from its top. ``check`` is called between the cells.
        ``on_name`` gets the position, whether known and whether an extra view supplied the name."""
        looks: dict[bool, dict[Place, Look]] = {False: {}, True: {}}  # those for neighbors apart
        for place, cell in cells.items():
            check()
            looks[self._versions and for_neighbor(cell)][place] = self._matcher.look(cell)
        matches = {place: match for some in looks.values()
                   for place, match in zip(some, self._matcher.name(list(some.values())))}
        names: dict[Place, str] = {}
        guesses: dict[Place, str] = {}
        for place, cell in cells.items():
            check()
            match = matches[place]
            said = {name for name in (match.name if match and match.sure else None, self._before.name(cell)) if name}
            checked = False
            conflict = len(said) > 1
            if len(said) == 1:
                names[place] = next(iter(said))
            elif (not said and other_views and match and match.name in self._by_look
                  and match.margin >= MIN_MARGIN and match.score >= RIVAL_SCORE):
                views = other_views(place)
                if any(view is not cell for view in views):
                    checked = True
                    confirmed = self._confirmed(cell, match, views, check)
                    conflict = confirmed is False
                    if confirmed:
                        names[place] = match.name
            record("bag.name", initial=len(said) == 1, resolved=place in names, conflict=conflict, rechecked=checked)
            if on_name:
                on_name(place, place in names, not said and place in names)
            if place not in names:
                guesses[place] = f"{match.name} {match.score:.2f} {match.margin:.2f}" if match else "-"
        return names, guesses

    def _confirmed(self, first: Frame, guess: Match, views: Sequence[Frame], check: Callable[[], None]) -> bool | None:
        """True when confirmed, False on a contradiction, None for insufficient evidence. Only True skips the card."""
        confirmed = False
        examined: set[int] = set()
        quality = cell_disc(first)[0]
        for cell in views:
            if cell is first or id(cell) in examined:
                continue
            check()
            examined.add(id(cell))
            if cell_disc(cell)[0] != quality:
                return False
            match, = self._matcher.name([self._matcher.look(cell)])
            if not match or match.margin < MIN_MARGIN or match.score < RIVAL_SCORE:
                return None
            if match.name != guess.name:
                return False
            cached = self._before.name(cell)
            if cached and cached != guess.name:
                return False
            if match.sure or cached == guess.name:
                confirmed = True
            elif (not confirmed and self._items.complete and max(match.score, guess.score) >= MIN_SCORE
                  and self._before.corroborates(first, cell, guess.name)):
                confirmed = True
        return True if confirmed else None

    def opened_now(self, cell: Frame) -> str | None:
        """The name of a cell that looks like one opened in this scan: goods fill several cells."""
        return self._now.name(cell)

    def on_card(self, cell: Frame, texts: Sequence[str]) -> str | None:
        """The item the ``texts`` on the card of ``cell`` name."""
        return name_on_card(self._items, cell_disc(cell)[0], texts)

    def unlisted(self, cards: Sequence[Sequence[str]]) -> str | None:
        """A name that is in no list here, when all of the ``cards`` read from a cell say the same."""
        return unlisted_name(self._items, cards)

    def learn(self, name: str, cell: Frame) -> ItemPicture | None:
        """``cell`` was opened and is ``name``. Returns the picture to know it by next time; None for an
        item that shares its look with another one or may do so, and so has to be opened every time."""
        if name not in self._by_look:
            return None
        if not self._items.ordered:
            self._now.add(name, cell)
        return cell_picture(cell)


__all__ = ["BackpackNames", "Place"]
