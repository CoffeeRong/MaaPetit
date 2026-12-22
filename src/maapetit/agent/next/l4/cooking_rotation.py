"""自动做菜 with several ingredients chosen for a slot (``SlotChoice.others``): the slot uses one of
them at a time and turns to the next when it runs out.

The cooking screen shows one ingredient a slot, so a round never mixes them: what is left of one
is cooked first, in a smaller round if need be, and the next round uses the next one. The order is
settled once a dish: ingredients the inventory record has first, the lower quality before the
higher, then the larger stock; those the record does not have come last, since the bag may hold
more than the last scan saw. Reading a slot's list for one that is not there takes seconds, so
after ``MAX_MISSES`` of them in a row the rest are not tried.

Slots may share ingredients. As far as the inventory record goes, a slot takes the first one in
its order that still leaves enough for every slot to cook the portions ahead, and only for as many
portions as that holds: an ingredient that is another slot's only one is left to it. Past what the
record knows the order alone decides.

Nothing here looks at the screen: the stove cooks one ingredient a slot as before and says which
slots ran out (``CookRun.spent``).
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations

from maapetit.agent.next.l3 import SlotChoice

MAX_MISSES = 5  # ingredients in a row the list did not have, before those the record lacks are given up
NAMED = 4  # ingredients named in a log line before 等 N 种


def listed(names: Sequence[str]) -> str:
    """``「甲」「乙」「丙」``, or the first few and how many there are."""
    shown = "".join(f"「{name}」" for name in names[:NAMED])
    return shown if len(names) <= NAMED else f"{shown}等 {len(names)} 种"


def enough(stock: Mapping[str, int], needs: Sequence[tuple[Collection[str], int]]) -> bool:
    """Whether ``stock`` fills every need at once: (ingredients that will do, units), a unit going to
    one need only. It does when no group of needs asks for more than all that any of them takes
    (Hall's theorem)."""
    held: dict[int, int] = {}  # units by the needs that take them, a bit each
    for name, units in stock.items():
        takers = sum(1 << at for at, (names, _) in enumerate(needs) if name in names)
        held[takers] = held.get(takers, 0) + units
    return all(sum(units for takers, units in held.items() if takers & group)
               >= sum(units for at, (_, units) in enumerate(needs) if group >> at & 1)
               for group in range(1, 1 << len(needs)))


def _largest(limit: int, holds: Callable[[int], bool]) -> int:
    """The largest count from 1 to ``limit`` for which ``holds``, 0 for none; a count holds only
    when every smaller one does."""
    return bisect_left(range(1, limit + 1), True, key=lambda count: not holds(count))


@dataclass(frozen=True)
class Turn:
    """What the slots use next."""

    choices: tuple[SlotChoice, ...]
    most: int  # portions to cook before looking again, so that enough is left for every slot; 0: no limit


class Rotation:
    """The ingredient each chosen slot uses now. ``choose`` builds the choice of one ingredient for
    a slot; ``quality`` is its quality rank; ``units`` the units the inventory record knows the slot
    may take of it, and whether there are surely no more."""

    def __init__(self, choices: Sequence[SlotChoice], *, max_rank: int, choose: Callable[[int, str], SlotChoice],
                 quality: Callable[[str], int], units: Callable[[SlotChoice], tuple[int, bool]]):
        self._choose = choose
        self._units = units
        self._stock: dict[str, int] = {}  # units known to be left
        self._sure = True  # the record knows of every unit
        self._order: dict[int, list[str]] = {}
        self._held: dict[int, str] = {}  # slots taken over from the game, with the one ingredient they use
        self._using: dict[int, str] = {}
        self._misses = 0
        self.gave_up = False  # some were not tried after ``MAX_MISSES``
        self.out_of_range: list[str] = []  # chosen for a slot, but above the quality range
        for choice in choices:
            names = [name for name in choice.names if quality(name) <= max_rank]
            self.out_of_range += [name for name in choice.names if name not in names and name not in self.out_of_range]
            for name in names:
                self._count(choice.index, name)
            self._order[choice.index] = sorted(names, key=lambda name: (
                not self._stock[name], quality(name), -self._stock[name]))

    def _count(self, index: int, name: str) -> None:
        if name not in self._stock:
            self._stock[name], sure = self._units(self._choose(index, name))
            self._sure = self._sure and sure

    @property
    def names(self) -> tuple[str, ...]:
        """Every ingredient still open to some slot."""
        return tuple(dict.fromkeys(name for names in self._order.values() for name in names))

    @property
    def held_out(self) -> tuple[int, str] | None:
        """A slot taken over from the game whose ingredient ran out, and that ingredient."""
        return next(((index, name) for index, name in self._held.items() if not self._order[index]), None)

    def hold(self, choices: Sequence[SlotChoice]) -> bool:
        """Plan for the slots among ``choices`` taken over from the game too (``guard_slots``). Each
        keeps to its one ingredient. False when there are none that were not known yet."""
        fresh = [choice for choice in choices if choice.index not in self._order]
        for choice in fresh:
            self._held[choice.index] = choice.name
            self._order[choice.index] = [choice.name]
            self._count(choice.index, choice.name)
        return bool(fresh)

    def current(self, left: int = 0) -> Turn | None:
        """One ingredient for every slot, with ``left`` portions to cook (0: until they run out), or
        None when a slot has none left to try."""
        if not all(self._order.values()):
            return None
        slots = sorted(self._order)
        known = sum(self._stock.values())
        ahead = _largest(min(left, known) if left > 0 else known, self._covers)
        using: dict[int, str] = {}

        def leaves_enough(portions: int) -> bool:
            """The rest of those ahead can still be cooked after ``portions`` with ``using``."""
            return enough(self._stock, [
                *(((name,), portions) for name in using.values()),
                *((self._order[index], ahead - (portions if index in using else 0)) for index in slots)])

        for index in slots:
            order = sorted(self._order[index], key=lambda name: not self._stock[name])
            for name in order if ahead else ():
                using[index] = name
                if leaves_enough(1):
                    break
            else:
                using[index] = order[0]
        self._using = using
        most = _largest(ahead, leaves_enough)
        runs_out = min(self._stock[name] // list(using.values()).count(name) for name in using.values())
        return Turn(tuple(self._choose(index, using[index]) for index in slots),
                    most if most < min(ahead, runs_out) else 0)

    def _covers(self, portions: int) -> bool:
        """The units known to be left make ``portions`` from what is chosen."""
        return enough(self._stock, [(names, portions) for names in self._order.values()])

    def short(self, portions: int) -> str:
        """Why ``portions`` cannot be cooked from everything chosen, by the inventory record; "" when
        they can, or when the record cannot tell for one of the ingredients. Slots may share
        ingredients: any group of them needs a unit each a portion from what they may use together."""
        if portions <= 0 or not self._sure:
            return ""
        for size in range(1, len(self._order) + 1):
            for slots in combinations(sorted(self._order), size):
                names = dict.fromkeys(name for index in slots for name in self._order[index])
                have, need = sum(self._stock[name] for name in names), portions * size
                if have < need:
                    where = "、".join(f"第 {index + 1} 格" for index in slots)
                    return (f"{where}选的食材按库存记录一共只能用 {have} 个，不够做 {portions} 份（需 {need} 个）；"
                            "库存有变化时先重新扫描库存，或把份数改成 0 做到用完")
        return ""

    def cooked(self, portions: int) -> None:
        """Take ``portions`` cooked with the current ingredients off what is known to be left."""
        for name in self._using.values():
            self._stock[name] = max(0, self._stock[name] - portions)

    def turn(self, spent: Sequence[int], cooked: bool) -> bool:
        """Turn the slots ``spent`` to their next ingredient after a cook (``cooked``: it made
        something). False when a slot has none left, or only ones the record does not have after
        ``MAX_MISSES`` in a row were not there."""
        self._misses = 0 if cooked else self._misses + 1
        for index in self._turning(spent):
            names = self._order[index]
            names.remove(self._using[index])
            if self._misses >= MAX_MISSES and names and not any(self._stock[name] for name in names):
                names.clear()
                self.gave_up = True
        return all(self._order.values())

    def _turning(self, spent: Sequence[int]) -> list[int]:
        """The slots to turn. When an ingredient has units left but not one for each slot using it, no
        slot has to while what is known to be left makes another portion: ``current`` shares it out.
        Else one that has another ingredient turns, if any does."""
        turning: list[int] = []
        for name in dict.fromkeys(self._using[index] for index in spent):
            users = [index for index, used in self._using.items() if used == name]
            if set(users) <= set(spent):
                self._stock[name] = 0
                turning += users
                continue
            self._stock[name] = min(self._stock[name], len(users) - 1)
            if not self._covers(1):
                turning.append(max(users, key=lambda index: (len(self._order[index]) > 1, index)))
        return turning
