"""Ingredient budgets for cooking, as plain arithmetic: what a chosen ingredient's stacks allow
(within the quality and star range, less a reserve), how slots that share an ingredient split
it, how many portions that makes, and the most a round may cook.

A reserve (``Reserve``) is set per star level: at least so many 1★, 2★ and 3★ units stay, and
the slots chosen for the ingredient may be held to some star levels of their own. A star level
may give what its stock holds beyond its reserve, and the ingredient the sum over the levels it
may use. The old format keeps a number of every star level together and is still read.

Nothing here looks at the screen or keeps state: the inputs are the stacks read off the slot
list and the limits, the outputs are units and portions. ``cooking_slots``, ``cooking_stove``
and ``cooking_free`` take their numbers from here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from maapetit.agent.next.l2.cooking_stove import MAX_BATCH

# One stack of an ingredient in the slot list: (stars, quality rank, units; None when unread).
Stack = tuple[int, int, int | None]
StockProblem = Literal["out_of_range", "unreadable", "reserve_unreadable"]
NO_STARS = 0  # the star level of a material without star levels: its stacks show none (key "0")
STAR_LEVELS = (1, 2, 3)


@dataclass(frozen=True)
class Reserve:
    """What to leave of one ingredient, and the star levels its chosen slots may use.

    ``keep`` gives the units to leave of each star level, indexed 0 to 3 (0 is a material without
    star levels). ``stars`` are the star levels its chosen slots may use; None leaves that to the
    task's 默认可用星级. ``total`` is the old format: units to leave of every star level and
    quality together. It is never set with the other two."""

    keep: tuple[int, int, int, int] = (0, 0, 0, 0)
    stars: tuple[int, ...] | None = None
    total: int = 0

    @property
    def by_star(self) -> bool:
        """Set per star level (the current format): a star range of its own or a level's reserve."""
        return self.stars is not None or any(self.keep)

    @property
    def empty(self) -> bool:
        """Nothing to honour: no reserve and no star range of its own."""
        return not self.by_star and self.total <= 0

    def allows(self, stars: int, max_stars: int = 3) -> bool:
        """A stack showing ``stars`` may go into a slot chosen for the ingredient. Without settings
        per star level the task's range (``max_stars``) decides, and a stack showing no stars
        always may, as before. With them, the ingredient's own range decides (the task's when it
        has none), and a stack showing no stars may only when no star level has a reserve: its
        level cannot be told, so it could be one meant to be kept."""
        if not self.by_star:
            return stars <= max_stars
        if stars == NO_STARS:
            return self.stars is None and not any(self.keep[1:])
        return stars in self.stars if self.stars is not None else stars <= max_stars

    def kept(self, stars: int) -> int:
        """Units to leave of star level ``stars``."""
        return self.keep[stars] if 0 <= stars < len(self.keep) else 0

    def pool(self, stars: int) -> int | None:
        """The pool a stack showing ``stars`` counts in: its star level, or None for every level
        together (no settings per star level)."""
        return stars if self.by_star else None

    def describe(self) -> str:
        """For the log, e.g. ``只用 1★，1★ 留 4 个``; "" when there is nothing to honour."""
        if not self.by_star:
            return f"所有星级合计留 {self.total} 个" if self.total > 0 else ""
        parts = []
        if self.stars is not None:
            parts.append("只用 " + "、".join(f"{stars}★" for stars in self.stars))
        kept = [f"{stars}★ 留 {count} 个" if stars else f"留 {count} 个"
                for stars, count in enumerate(self.keep) if count > 0]
        if kept:
            parts.append("、".join(kept))
        return "，".join(parts)


NO_RESERVE = Reserve()


@dataclass(frozen=True)
class Pool:
    """Units of one ingredient that one reserve covers: one star level (``stars``), or every
    level together (None, without settings per star level)."""

    stars: int | None
    in_range: int  # units in the allowed stacks of the pool
    total: int | None  # units of every stack of the pool, those outside the range too; counted only for a reserve
    keep: int  # units to leave
    usable: int  # units that may be used: those in range, less what the reserve must leave

    def describe(self) -> str:
        """For a stop reason, e.g. ``1★ 共 10 个、留 4 个、可用 6 个``."""
        level = f"{self.stars}★ " if self.stars else ""
        if self.keep > 0 and self.total is not None:
            return f"{level}共 {self.total} 个、留 {self.keep} 个、可用 {self.usable} 个"
        return f"{level}可用 {self.usable} 个"


@dataclass(frozen=True)
class Stock:
    """What one chosen ingredient's stacks allow, or why that cannot be told (``problem``)."""

    allowed: tuple[Stack, ...]  # the stacks within the quality and star range, fewest stars first
    in_range: int  # units in those stacks
    total: int | None  # units of every stack, counted only for a reserve of the old format
    usable: int  # units that may be used: those in range, less what the reserve must leave
    problem: StockProblem | None = None
    pools: tuple[Pool, ...] = ()  # by star level (or one for every level), fewest stars first

    @property
    def reserved(self) -> bool:
        """A reserve, not the range, is what limits the units."""
        return any(pool.total is not None and pool.usable < pool.in_range for pool in self.pools)

    def room(self) -> dict[int | None, int]:
        """Units each pool may still give, by ``Pool.stars``."""
        return {pool.stars: pool.usable for pool in self.pools}


def _pool(stars: int | None, allowed: Sequence[Stack], every: Sequence[Stack], keep: int) -> Pool | None:
    """The pool of ``allowed`` stacks, with the reserve taken off ``every`` stack of it; None when
    a count the reserve needs does not read."""
    in_range = sum(stack[2] or 0 for stack in allowed)
    if keep <= 0:
        return Pool(stars, in_range, None, 0, in_range)
    if any(stack[2] is None for stack in every):
        return None
    total = sum(stack[2] or 0 for stack in every)
    return Pool(stars, in_range, total, keep, max(0, min(in_range, total - keep)))


def read_stock(stacks: Sequence[Stack], *, max_rank: int, max_stars: int = 3,
               reserve: Reserve = NO_RESERVE) -> Stock:
    """The stock the stacks allow. The range bounds the stacks counted: quality up to
    ``max_rank``, and the star levels ``reserve.allows``. A reserve counts every stack of what it
    covers, those outside the range too, so all their counts must read; a stack the survey missed
    only lowers the total, never raises what may be used. Per star level each level is a pool of
    its own: it may give what it holds in range, but no more than its stock less its reserve; the
    old format pools every level. ``problem`` is set when no stack is in range (``out_of_range``),
    a count in range does not read (``unreadable``), or one a reserve needs does not
    (``reserve_unreadable``, with the units in range still counted and the pool without its
    total)."""
    allowed = tuple(sorted((stack for stack in stacks if stack[1] <= max_rank and reserve.allows(stack[0], max_stars)),
                           key=lambda stack: (stack[0], stack[1])))
    if not allowed:
        return Stock((), 0, None, 0, "out_of_range")
    if any(stack[2] is None for stack in allowed):
        return Stock(allowed, 0, None, 0, "unreadable")
    in_range = sum(stack[2] or 0 for stack in allowed)
    if not reserve.by_star:
        pool = _pool(None, allowed, stacks, reserve.total)
        if pool is None:
            return Stock(allowed, in_range, None, in_range, "reserve_unreadable",
                         (Pool(None, in_range, None, reserve.total, in_range),))
        return Stock(allowed, in_range, pool.total, pool.usable, None, (pool,))
    pools: list[Pool] = []
    for level in sorted({stack[0] for stack in allowed}):
        keep = reserve.kept(level)
        pool = _pool(level, [stack for stack in allowed if stack[0] == level],
                     [stack for stack in stacks if stack[0] == level], keep)
        if pool is None:
            pools.append(Pool(level, sum(stack[2] or 0 for stack in allowed if stack[0] == level), None, keep, 0))
            return Stock(allowed, in_range, None, in_range, "reserve_unreadable", tuple(pools))
        pools.append(pool)
    return Stock(allowed, in_range, None, sum(pool.usable for pool in pools), None, tuple(pools))


def consumed(placed: Mapping[int | None, int], done: int) -> dict[int | None, int]:
    """What ``done`` portions took, by pool, from one slot that was filled with ``placed`` units
    by pool. A slot filled from one pool gives every unit from it, over as many rounds as the
    game refills it from the same stack. A slot filled from several pools is filled again every
    round, and which of its units went is not known: each pool is taken to have given as many
    as it could (at most ``done``), so the sum may be more than ``done``, never less."""
    if done <= 0 or not placed:
        return {}
    if len(placed) == 1:
        return {pool: done for pool in placed}
    return {pool: min(units, done) for pool, units in placed.items()}


def carry_over(stock: Stock, known: Mapping[int | None, int], limit: int | None = None) -> Stock:
    """A fresh read raised, pool by pool, to what the bookkeeping knows is still usable
    (``known``: the first read of the cook less what the rounds since took, see ``consumed``).
    Both are never more than what is there: the read leaves out the units the slots hold when
    the list shows only what no slot holds, and the bookkeeping counts what the rounds took
    generously. So the larger one is safe, and units in the slots are not taken off twice.

    The raise is what the read may have left out, so it is never more than ``limit`` in all:
    the units the slots hold of the ingredient (None: not bounded). Fewest stars are raised
    first. A raised pool counts the units in its stock too, so ``usable`` stays within
    ``in_range`` and ``total`` and a stop reason reads true (review of #955)."""
    left = limit
    pools: list[Pool] = []
    added = 0
    for pool in stock.pools:
        lift = max(0, known.get(pool.stars, 0) - pool.usable)
        if left is not None:
            lift = min(lift, left)
            left -= lift
        if lift:
            pool = replace(pool, usable=pool.usable + lift, in_range=pool.in_range + lift,
                           total=None if pool.total is None else pool.total + lift)
            added += lift
        pools.append(pool)
    return replace(stock, pools=tuple(pools), usable=sum(pool.usable for pool in pools),
                   in_range=stock.in_range + added, total=None if stock.total is None else stock.total + added)


def slot_share(usable: int, uses: int) -> int:
    """Units one slot may take when ``uses`` slots of the dish share ``usable`` units: each
    portion takes one from each of them."""
    return usable // max(1, uses)


def portions_from_stock(stocks: Iterable[tuple[int | None, int]]) -> int:
    """Portions the chosen ingredients allow, from (usable units, slots it is chosen for) of
    each chosen slot; an unread stock allows none."""
    return min(((usable or 0) // max(1, uses) for usable, uses in stocks), default=0)


def slots_out(slots: Iterable[tuple[int, str]], left: Mapping[str, int]) -> tuple[int, ...]:
    """The slots that need another ingredient, from (slot, ingredient chosen for it) and the units
    ``left`` of the ingredients to look at. None left: every slot chosen for it. Some left, but not
    a unit for each of them: only the last one, so that the others go on with what is left."""
    using: dict[str, list[int]] = {name: [] for name in left}
    for index, name in slots:
        if name in using:
            using[name].append(index)
    out = [index for name, indexes in using.items() if left[name] < len(indexes)
           for index in (sorted(indexes) if left[name] <= 0 else [max(indexes)])]
    return tuple(sorted(out))


def portions_left(*, target: int, done: int, stock_limit: int | None = None, cooked: int = 0) -> int | None:
    """Portions still to cook: what is left of ``target`` (> 0), else of the portions the stock
    allowed when it was read (``stock_limit``), else None (no limit)."""
    if target > 0:
        return target - done
    if stock_limit is not None:
        return stock_limit - cooked
    return None


def round_cap(left: int | None, *held: int) -> int:
    """The most one round may cook: the least of what is left (no limit when None), what each
    chosen slot holds, and the most the batch bar goes to."""
    return min((MAX_BATCH, *(() if left is None else (left,)), *held))
