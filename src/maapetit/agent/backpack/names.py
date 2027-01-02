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
from dataclasses import dataclass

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


@dataclass(frozen=True)
class CellName:
    """A picture-only result. A plausible creature with no second view yet may benefit from one."""

    name: str | None
    match: Match | None
    checked: bool = False
    conflict: bool = False
    wait: bool = False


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
        self._read: dict[Place, tuple[Frame, tuple[Frame, ...], CellName]] = {}

    def single(self, place: Place, cell: Frame, views: Sequence[Frame], check: Callable[[], None]) -> CellName:
        """Unordered tabs only. Reuse a decision exactly while its evidence is unchanged.
        Counters are recorded once, when the whole list is reconciled in name()."""
        assert not self._items.ordered
        previous = self._read.get(place)
        if previous is not None and previous[0] is cell:
            _, old, result = previous
            if (not result.wait and not result.checked) or (
                len(old) == len(views) and all(a is b for a, b in zip(old, views))
            ):
                return result
            match = result.match
        else:
            match, = self._matcher.name([self._matcher.look(cell)])
        result = self._decide(cell, match, views, check)
        self._read[place] = cell, tuple(views), result
        return result

    def _decide(self, cell: Frame, match: Match | None, views: Sequence[Frame], check: Callable[[], None]) -> CellName:
        said = {name for name in (match.name if match and match.sure else None, self._before.name(cell)) if name}
        if said:
            return CellName(next(iter(said)) if len(said) == 1 else None, match, conflict=len(said) > 1)
        if not match or match.name not in self._by_look or match.margin < MIN_MARGIN or match.score < RIVAL_SCORE:
            return CellName(None, match)
        if not any(view is not cell for view in views):
            return CellName(None, match, wait=True)
        confirmed = self._confirmed(cell, match, views, check)
        return CellName(match.name if confirmed else None, match, checked=True, conflict=confirmed is False)

    def reset_learned(self) -> None:
        """Rebuild from confirmed positions only when a join has become uncertain."""
        self._now = SeenCells()

    def name(self, cells: Mapping[Place, Frame], check: Callable[[], None], *,
             other_views: Callable[[Place], Sequence[Frame]] | None = None,
             on_name: Callable[[Place, bool, bool], None] | None = None) -> tuple[dict[Place, str], dict[Place, str]]:
        """The names of the cells that are certain, and for the others the best guess with its score
        and margin. ``cells`` is the whole list, from its top. ``check`` is called between the cells.
        ``on_name`` gets the position, whether known and whether an extra view supplied the name."""
        looks: dict[bool, dict[Place, Look]] = {False: {}, True: {}}  # those for neighbors apart
        if self._items.ordered:
            for place, cell in cells.items():
                check()
                looks[self._versions and for_neighbor(cell)][place] = self._matcher.look(cell)
        matches = {place: match for some in looks.values()
                   for place, match in zip(some, self._matcher.name(list(some.values())))}
        names: dict[Place, str] = {}
        guesses: dict[Place, str] = {}
        for place, cell in cells.items():
            check()
            views = other_views(place) if other_views else ()
            result = (self._decide(cell, matches[place], views, check) if self._items.ordered
                      else self.single(place, cell, views, check))
            if result.name is not None:
                names[place] = result.name
            else:
                match = result.match
                guesses[place] = f"{match.name} {match.score:.2f} {match.margin:.2f}" if match else "-"
            recovered = result.checked and result.name is not None
            record("bag.name", initial=not recovered and result.name is not None, resolved=result.name is not None,
                   conflict=result.conflict, rechecked=result.checked)
            if on_name:
                on_name(place, result.name is not None, recovered)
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
