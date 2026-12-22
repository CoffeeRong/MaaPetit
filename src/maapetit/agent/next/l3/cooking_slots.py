"""L3 macros for the cooking screen's ingredient slots: put a chosen ingredient into a slot
through its list, and check what a slot shows.

Split out of ``cooking_stove`` (behaviour unchanged). These macros read the slot list and the
slots with the existing L2 detectors (``IngredientPicker`` and the stove's slot finder) and
return the units put in and, when that failed, why. They never click 开始烹饪: what they may use
of the cooking screen is ``StoveView``, which has no start; ``StoveMacros`` decides on cooking.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from maapetit.agent.cooking_vision import CookStartButton, SlotSafetyReport
from maapetit.agent.next.l2 import Batch, DetectionFailed, Observation
from maapetit.agent.next.l2.cooking_picker import IngredientPicker, SlotIcon
from maapetit.agent.next.l2.cooking_stove import MAX_BATCH
from maapetit.agent.task_control import TaskStopped

from .cooking_budget import NO_RESERVE, Reserve, Stack, Stock, carry_over, consumed, read_stock, slot_share

MAX_PICKER_PAGES = 30
# Page turns a walk from a remembered page (``_walk_picker``'s ``start``) may take before it starts
# over from the top.
HINT_PAGES = 3
PLUS_RUNS = 3  # runs of "+" for one stack, each read once after it
PLUS_STALE_LOOKS = 2  # runs refused unsent (stale) before giving up on the stack
STALE_LOOKS = 2  # badge clicks refused unsent (stale) before the take-out fails
STOPPED = "任务已停止"


class StoveView(Protocol):
    """What the slot macros may use of the cooking screen (``CookingStoveVision``): looking,
    waiting and the log. It has no 开始烹饪."""

    @property
    def stopped(self) -> bool: ...

    def observe(self) -> Observation: ...

    def wait(self, seconds: float) -> None: ...

    def slots(self, observation: Observation, tier: str) -> SlotSafetyReport: ...

    def button(self, observation: Observation) -> CookStartButton | None: ...

    def batch(self, observation: Observation, button: CookStartButton) -> Batch: ...

    def log(self, text: str) -> None: ...


@dataclass(frozen=True)
class SlotChoice:
    """Put ``name`` into slot ``index`` (top to bottom); ``candidates`` are what the slot accepts.
    ``tabs`` gives the list tab (``INVENTORY_TABS`` index) each candidate sits under. ``reserve``
    says what to leave of the ingredient after cooking, per star level, and which star levels
    the slot may use (``cooking_budget.Reserve``). ``others`` are more ingredients the plan lets the
    slot use: the macros here only ever put ``name`` in, and the task turns to the next one between
    cooks (``l4.cooking_rotation``)."""

    index: int
    name: str
    candidates: tuple[str, ...]
    tabs: tuple[tuple[str, int], ...] = ()
    reserve: Reserve = NO_RESERVE
    others: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        """Every ingredient the plan lets the slot use, in the order chosen."""
        return (self.name, *self.others)

    def tab(self, name: str) -> int:
        """The list tab holding ``name``; 0 (全部) when not known."""
        return next((tab for known, tab in self.tabs if known == name), 0)


@dataclass
class SlotPlan:
    """A chosen slot during one ``cook``: what the list showed and which stack fed it last."""

    choice: SlotChoice
    stock: int | None = None  # units it may use: within the quality and star range, less the reserve
    stack: tuple[int, int] | None = None  # (stars, rank) of the one stack that filled it last
    first: int = 0  # units it might use when the cook began (``StoveMacros.cook`` with ``rotate``)
    left: int = 0  # units that stack may still give after the rounds cooked from it (less where a reserve holds back)
    shared: bool = False  # the ingredient is chosen for another slot too
    out: bool = False  # the list showed no unit of the ingredient this slot may use (another ingredient could)


@dataclass(frozen=True)
class SlotSeen:
    """A chosen slot on one picture: where it is and what its icon reads as."""

    index: int
    want: str
    center: tuple[int, int] | None  # None: the picture shows no slot at that place
    icon: SlotIcon | None

    @property
    def verdict(self) -> bool | None:
        """True: surely the chosen ingredient. False: surely another one, or no slot there. None:
        this picture cannot tell (the icon matches nothing well enough, or two too closely)."""
        if self.center is None or self.icon is None:
            return False
        if self.icon.sure:
            return self.icon.name == self.want
        return None

    def describe(self) -> str:
        """For the log: what the slot was taken for."""
        slot = f"第 {self.index + 1} 格指定「{self.want}」"
        if self.center is None or self.icon is None:
            return f"{slot}，画面上没有找到这一格"
        if self.icon.sure:
            return f"{slot}，认出的是「{self.icon.name}」"
        guesses = "、".join(f"「{name}」{score:.2f}" for name, score in self.icon.ranking[:2])
        return f"{slot}，认不准（最像{guesses}）"

    def record(self) -> dict[str, object]:
        """For the failure record: the slot, what was wanted and what each candidate scored."""
        found: dict[str, object] = {"slot": self.index + 1, "want": self.want, "center": self.center}
        if self.icon is not None:
            found.update(self.icon.record())
        return found


@dataclass
class _Ledger:
    """What one chosen ingredient may still give within one ``cook``, by pool, kept across its
    rounds (``SlotMacros._carry``), and how each slot chosen for it was filled last: (its plan,
    units placed by pool, ``plan.left`` right after). The cook loop takes the round's portions
    off ``plan.left`` of every plan, so the difference tells what each slot gave since."""

    usable: dict[int | None, int] = field(default_factory=dict)
    fills: list[tuple[SlotPlan, dict[int | None, int], int]] = field(default_factory=list)


RARITY_RANK = {"normal": 0, "blue": 1, "purple": 2, "gold": 3}  # a slot's background, as a list rank


@dataclass(frozen=True)
class SlotShown:
    """What slot ``index`` (top to bottom) shows on the cooking screen: its ingredient as matched
    (``icon``; a name only when ``sure``) and the rank of its background (None when unknown)."""

    index: int
    icon: SlotIcon
    rank: int | None

    @property
    def name(self) -> str | None:
        return self.icon.name if self.icon.sure else None


class SlotMacros:
    """L3 for the ingredient slots of the cooking screen. Holds only L2 visions: what it may use
    of the stove (``StoveView``) and the slot picker."""

    def __init__(self, stove: StoveView, picker: IngredientPicker):
        self._stove = stove
        self._picker = picker
        self._ledgers: dict[str, _Ledger] = {}  # by ingredient, for the cook under way
        # Where things were seen in the list, as the thumb top of their page, by tab: each stack by
        # (name, tab, stars, rank); an ingredient's first stack, and a stack in a slot, by (name, tab).
        self._stack_pages: dict[tuple[str, int, int, int], int] = {}
        self._first_pages: dict[tuple[str, int], int] = {}
        self._badge_pages: dict[tuple[str, int], int] = {}
        self._bare = False  # the dish has no batch control, so no counts under its slots (``_without_bar``)

    def _check_stop(self) -> None:
        if self._stove.stopped:
            raise TaskStopped(STOPPED)

    def _walk_picker(self, visit: Callable[[Observation], bool], start: int | None = None, *, before: int = 0,
                     first: Callable[[Observation], bool] | None = None,
                     restart: Callable[[], None] | None = None) -> bool:
        """From the top of the picker list, page down and call ``visit`` on each page until it
        returns True (True) or the list ends (False). The first page turn waits for the list to
        hold still (it slides in, and redraws after a tab change).

        With ``start`` (a page's thumb top, seen before) the walk begins there instead, ``before``
        pages higher (``IngredientPicker.seek``). The list may have changed since: when its first
        page fails ``first``, or ``HINT_PAGES`` page turns from there do not find it, the walk
        starts over from the top."""
        picker = self._picker
        observation = picker.settled(self._stove.observe())
        if start is not None and picker.thumb(observation) is not None:
            observation = picker.seek(observation, start, before=before)
            if first is None or first(observation):
                for turn in range(HINT_PAGES + 1):
                    self._check_stop()
                    if visit(observation):
                        return True
                    following = picker.scroll(self._stove.observe()) if turn < HINT_PAGES else None
                    if following is None:
                        break
                    observation = following
            self._stove.log("食材列表在记下的位置附近没找到，从顶上重新找。")
            if restart is not None:
                restart()  # what the walk from there tallied is counted again from the top
        for _ in range(MAX_PICKER_PAGES):
            upper = picker.scroll(observation, upward=True)
            if upper is None or upper is observation:
                break
            observation = upper
        for _ in range(MAX_PICKER_PAGES):
            self._check_stop()
            if visit(observation):
                return True
            following = picker.scroll(self._stove.observe())
            if following is None:
                return False
            observation = following
        return False

    def _top(self, observation: Observation) -> int | None:
        thumb = self._picker.thumb(observation)
        return thumb[0] if thumb is not None else None

    def prepare(self, plan: SlotPlan, want: int, max_rank: int = 3,
                need: tuple[int, int] | None = None, max_stars: int = 3, *,
                uses: int = 1, budget: dict[str, int] | None = None) -> tuple[int, str | None]:
        """Make the slot of ``plan`` hold ``want`` units of its chosen ingredient, from the cooking
        screen back to it. Returns (units in the slot, None) or (0, why not, user-facing).

        When the slot already shows the ingredient and the one stack it was filled from still
        holds a round, the game refills from that stack: nothing to do. Otherwise, as players do
        it, in the slot's list: read every stack of the ingredient with its count, take as usable
        the stacks within ``max_rank`` and the star range (the choice's reserve may have its own,
        else ``max_stars``) less what the reserve leaves of each star level (``cooking_budget``),
        refuse when ``need`` (units, portions) is more than that (the game would quietly mix in
        another ingredient and still show this one), take the game's choice out with its badge
        ``−``, then click the stacks with the fewest stars first and ``+`` up to ``want``, never
        past the usable units of a star level.

        ``uses`` is how many slots of the dish the ingredient is chosen for: a slot then takes at
        most its share of the usable units. ``budget`` holds, for this round, the usable units
        read for each ingredient and what each of its star levels may still give: the first of
        its slots reads them, and the others go by that count less what the slots before took,
        since a list that shows what is left drops once the first slot is filled, and one that
        does not would let each slot take the same units of a level."""
        try:
            return self._prepare(plan, want, max_rank, need, max_stars, uses=uses, budget=budget)
        except DetectionFailed as error:  # the picture kept going out of date: nothing old was clicked
            return 0, str(error)

    def _prepare(self, plan: SlotPlan, want: int, max_rank: int = 3,
                 need: tuple[int, int] | None = None, max_stars: int = 3, *,
                 uses: int = 1, budget: dict[str, int] | None = None) -> tuple[int, str | None]:
        """The steps of ``prepare``."""
        stove, picker = self._stove, self._picker
        choice = plan.choice
        observation = stove.observe()
        centers = self._slot_centers(observation)
        if choice.index >= len(centers):
            return 0, f"没有找到第 {choice.index + 1} 个食材槽"
        center = centers[choice.index]
        others = [c for i, c in enumerate(centers) if i != choice.index]
        held = picker.slot_icon(observation, center, choice.candidates)
        self._bare = False
        seen, placed = self._read_placed(center)
        if not placed and self._without_bar(seen):
            self._bare = True
            placed = self._units(seen, center)
        if placed is None:
            return 0, f"读不到第 {choice.index + 1} 个槽位的数量"
        if (plan.stack is not None and plan.left >= want and placed >= want
                and held.sure and held.name == choice.name):
            return want, None
        if placed > 0 and (not held.sure or held.name is None):
            return 0, f"认不出第 {choice.index + 1} 个槽位里现在的食材"
        hold = self._holding(observation, centers, plan, uses)
        index = choice.index

        def slot_center(seen: Observation) -> tuple[int, int] | None:
            found = self._slot_centers(seen)
            return found[index] if index < len(found) else None

        picker.click_found(observation, slot_center, delay=0.4)  # aimed again on a new picture when stale
        for _ in range(4):
            if picker.is_open(stove.observe()):
                break
            stove.wait(0.25)
        else:
            return 0, "点开食材槽后没有出现食材列表"
        started, pages = picker.now(), picker.pages
        try:
            problem, units = self._swap(plan, center, others, held.name if placed > 0 else None, want, max_rank,
                                        need, max_stars, uses=uses, budget=budget, holding=placed, hold=hold)
        except DetectionFailed as error:
            # A step in the list could not confirm its result: the list still gets its record and is closed.
            problem, units = str(error), 0
        stove.log(f"选料「{choice.name}」：翻页 {picker.pages - pages} 次，用时 {picker.now() - started:.1f} 秒。")
        if problem is not None:
            picker.diagnostic(f"指定食材：{problem}", stove.observe(),
                              {"slot": choice.index, "want": choice.name, "count": want, "held": held.name,
                               "stock": plan.stock})
        try:
            picker.back(stove.observe())
        except DetectionFailed as error:
            return 0, f"{problem}；{error}" if problem is not None else str(error)
        for _ in range(4):
            stove.wait(0.3)
            back = stove.observe()
            if not picker.is_open(back) and stove.button(back) is not None:
                break
        else:
            return 0, problem or "没能从食材列表回到烹饪界面"
        return (0, problem) if problem is not None else (units, None)

    def seen(self, plan: SlotPlan, observation: Observation) -> SlotSeen:
        """What the plan's slot shows on ``observation`` (``SlotSeen``)."""
        centers = self._slot_centers(observation)
        index = plan.choice.index
        if index >= len(centers):
            return SlotSeen(index, plan.choice.name, None, None)
        icon = self._picker.slot_icon(observation, centers[index], plan.choice.candidates)
        return SlotSeen(index, plan.choice.name, centers[index], icon)

    def matches(self, plan: SlotPlan, observation: Observation | None = None) -> bool:
        """The cooking screen (``observation``, else a fresh picture) surely shows the chosen
        ingredient in the plan's slot."""
        return self.seen(plan, observation if observation is not None else self._stove.observe()).verdict is True

    def shown(self, observation: Observation, names: Sequence[Sequence[str]] | None = None) -> list[SlotShown]:
        """Each slot's ingredient on ``observation``, read off the cooking screen (nothing is
        clicked): matched against ``names[i]``, the names slot ``i`` accepts, or against every
        ingredient picture when they are not known. The game shows one ingredient in a slot even
        when it made up a short stock with another, so this is what the slot shows, not all it holds."""
        every: tuple[str, ...] | None = None
        found = []
        slots = sorted(self._stove.slots(observation, "gold").slots, key=lambda slot: slot.center[1])
        for index, slot in enumerate(slots):
            accepts = names[index] if names is not None and index < len(names) else ()
            if not accepts:
                every = every if every is not None else self._picker.names()
                accepts = every
            icon = self._picker.slot_icon(observation, slot.center, accepts)
            found.append(SlotShown(index, icon, RARITY_RANK.get(slot.rarity)))
        return found

    def _slot_centers(self, observation: Observation) -> list[tuple[int, int]]:
        return sorted((slot.center for slot in self._stove.slots(observation, "gold").slots), key=lambda c: c[1])

    def _read_placed(self, center: tuple[int, int]) -> tuple[Observation, int | None]:
        """Units in the slot (``_units``), looked at twice before giving up."""
        stove = self._stove
        for _ in range(2):
            observation = stove.observe()
            units = self._units(observation, center)
            if units is not None:
                return observation, units
            stove.wait(0.2)
        return observation, None

    def _units(self, observation: Observation, center: tuple[int, int]) -> int | None:
        """Units in the slot on ``observation``: its ``placed/portions`` text, 0 for an empty slot
        (dark, no text). The game writes no text under the slots of a dish below 掌握, which cooks
        one portion at a time (realtest 2026-12-21: 番茄炸鱼披萨 at 入门): a filled slot holds 1
        there. On any other dish its count did not read (None)."""
        counts = self._picker.slot_counts(observation, center)
        if counts is not None:
            return counts[0]
        if self._picker.slot_empty(observation, center):
            return 0
        return 1 if self._bare else None

    def _without_bar(self, observation: Observation) -> bool:
        """The cooking screen shows 开始烹饪 and surely no batch control."""
        button = self._stove.button(observation)
        return button is not None and self._stove.batch(observation, button).state == "none"

    def _swap(self, plan: SlotPlan, center: tuple[int, int], others: Sequence[tuple[int, int]], held: str | None,
              want: int, max_rank: int, need: tuple[int, int] | None,
              max_stars: int = 3, *, uses: int = 1, budget: dict[str, int] | None = None,
              holding: int = 0, hold: int = 0) -> tuple[str | None, int]:
        """In the slot's list: survey, refuse a short stock, take the game's choice out, fill.
        Each step works under the ingredient's own tab (shorter than 全部), and falls back to
        全部 when the tab does not show it. ``holding`` is the units the slot holds (of ``held``).

        From the second round on the slots hold the chosen ingredient again (the game refills
        them from the same stacks), and the list may count those units or not: some stacks show
        every unit, some only what no slot holds. Which one cannot be told from one picture, so
        the read is never raised by the units in the slots; instead the first read of the cook,
        less what the rounds took, is kept (``_carry``) and the larger of the two is used: both
        are at most what is there, so nothing is used twice and nothing is taken off twice."""
        choice, picker = plan.choice, self._picker
        shown: list[int | None] = [None]

        def show(tab: int) -> bool:
            if shown[0] == tab:
                return True
            if picker.show_tab(tab):
                shown[0] = tab
                return True
            return tab != 0 and show(0)

        tab = choice.tab(choice.name)
        if not show(tab):
            return "食材列表没能切换分类", 0
        stacks = self._survey(choice, tab, held)
        if not stacks and shown[0] != 0 and show(0):
            stacks = self._survey(choice, 0, held)
        tab = shown[0] if shown[0] is not None else 0
        if not stacks:
            plan.stock, plan.out = 0, True
            return f"食材列表里没有找到「{choice.name}」", 0
        reserve = choice.reserve
        stock = read_stock(stacks, max_rank=max_rank, max_stars=max_stars, reserve=reserve)
        scope = "品质范围" if max_stars >= 3 and reserve.stars is None else "品质和星级范围"
        if stock.problem == "out_of_range":
            plan.stock, plan.out = 0, True
            return f"「{choice.name}」只有超出{scope}的", 0
        if stock.problem == "unreadable":
            return f"读不清「{choice.name}」的库存数量", 0
        plan.stock = stock.usable
        if stock.problem == "reserve_unreadable":
            return _reserve_unread(choice.name, reserve, stock), 0
        if budget is not None and choice.name not in budget:
            stock = self._carry(plan, stock, hold)  # the round's first read of this ingredient
            plan.stock = stock.usable
        reserved = stock.reserved
        room = stock.room()
        if budget is not None:
            # The round's first read of this ingredient counts for all its slots, and a star level
            # gives no more than the slots before left of it (see ``prepare``). A later slot does
            # not go by its own read: one that leaves out what the slots hold would take off its
            # own units again.
            plan.stock = budget.setdefault(choice.name, plan.stock)
            for level, usable in list(room.items()):
                room[level] = budget.setdefault(_pool_key(choice.name, level), usable)
        if need is not None and plan.stock < need[0]:
            portions = f"{need[1]} 份" + (f"（需 {need[0]} 个）" if need[0] != need[1] else "")
            if reserved:
                return (f"「{choice.name}」{_reserve_text(reserve, stock)}，只能用 {plan.stock} 个，"
                        f"不够还要做的 {portions}；指定食材时不做超出可用数量的份数"), 0
            return (f"「{choice.name}」在{scope}内只有 {plan.stock} 个，不够还要做的 {portions}；"
                    "指定食材时不做超出库存的份数"), 0
        if reserved and plan.stock <= 0:
            plan.out = True
            return f"「{choice.name}」{_reserve_text(reserve, stock)}，没有可以用的了", 0
        share = slot_share(plan.stock, uses)
        if share <= 0:
            plan.out = True
            usable = f"只能用 {plan.stock} 个" if reserved else f"在{scope}内只有 {plan.stock} 个"
            slots = f"，{uses} 格都用它" if uses > 1 else ""
            return f"「{choice.name}」{usable}{slots}，不够做 1 份", 0
        if held is not None:
            if not show(choice.tab(held)):
                return "食材列表没能切换分类", 0
            problem = self._take_out(center, others, held, choice.candidates, shown[0] or 0)
            if problem is not None and shown[0] != 0 and show(0):
                problem = self._take_out(center, others, held, choice.candidates, 0)
            if problem is not None:
                return problem, 0
        if not show(tab):
            return "食材列表没能切换分类", 0
        # The units taken out go back to their stacks, which a list showing only what no slot
        # holds left out of the read: let a stack give that many more. Too many does no harm,
        # since what goes in never passes ``room`` and a stack gives no more than it has.
        back = holding if held == choice.name else 0
        stacks = tuple((stars, rank, (count or 0) + back) for stars, rank, count in stock.allowed)
        units, used = self._fill(center, choice, min(want, share), stacks, room, tab)
        if budget is not None:
            for level, left in room.items():
                budget[_pool_key(choice.name, level)] = left
        if not units:
            return f"没能把「{choice.name}」放进槽位", 0
        if len(used) == 1:
            # The stack is relied on to refill the slot: count only what the read showed of it.
            stack, _, could = used[0]
            plan.stack, plan.left = (stack[0], stack[1]), min(could, (stack[2] or 0) - back)
        else:
            plan.stack, plan.left = None, 0
        if budget is not None:
            self._record(plan, used)
        return None, units

    def _holding(self, observation: Observation, centers: Sequence[tuple[int, int]], plan: SlotPlan,
                 uses: int) -> int:
        """Units of ``plan``'s ingredient the slots hold on the cooking screen: all a read of its
        list can leave out. 0 when a slot not chosen for it shows it too: the game takes from it
        there, which the bookkeeping does not see, so no read may be raised (review of #955)."""
        name, index = plan.choice.name, plan.choice.index
        showing = []
        for at, center in enumerate(centers):
            icon = self._picker.slot_icon(observation, center, plan.choice.candidates)
            if icon.sure and icon.name == name:
                showing.append((at, center))
        if sum(1 for at, _ in showing if at != index) > uses - 1:
            return 0  # more slots than the others chosen for it show it
        held = 0
        for _, center in showing:
            held += self._units(observation, center) or 0
        return held

    def _carry(self, plan: SlotPlan, stock: Stock, hold: int = 0) -> Stock:
        """The round's first read of ``plan``'s ingredient, raised to what its bookkeeping knows
        is still usable (``cooking_budget.carry_over``), by no more than the ``hold`` units the
        slots hold of it (``_holding``). The bookkeeping starts with the cook's first read and
        takes off, for every slot chosen for the ingredient, what it gave since it was filled
        (``cooking_budget.consumed``). A plan it has not seen means a new cook."""
        name = plan.choice.name
        ledger = self._ledgers.get(name)
        if ledger is None or not any(member is plan for member, _, _ in ledger.fills):
            ledger = self._ledgers[name] = _Ledger()
        for index, (member, placed, mark) in enumerate(ledger.fills):
            for pool, units in consumed(placed, mark - member.left).items():
                if pool in ledger.usable:
                    ledger.usable[pool] -= units
            ledger.fills[index] = (member, placed, member.left)
        stock = carry_over(stock, ledger.usable, hold)
        ledger.usable = stock.room()  # a pool the list no longer shows is not counted on
        return stock

    def _record(self, plan: SlotPlan, used: Sequence[tuple[Stack, int, int]]) -> None:
        """Note how ``plan``'s slot was filled, for ``_carry`` in the rounds to come."""
        ledger = self._ledgers.get(plan.choice.name)
        if ledger is None:
            return
        placed: dict[int | None, int] = {}
        for stack, gave, _ in used:
            pool = plan.choice.reserve.pool(stack[0])
            placed[pool] = placed.get(pool, 0) + gave
        fills = [fill for fill in ledger.fills if fill[0] is not plan]
        ledger.fills = [*fills, (plan, placed, plan.left)]

    def _survey(self, choice: SlotChoice, tab: int, held: str | None = None) -> list[Stack]:
        """Every stack of the chosen ingredient as (stars, rank, count), top to bottom. Its stacks
        sit together in the list, so the walk stops at the first page past them. Notes the page of
        each stack, and of a stack of ``held`` in a slot when one shows on the way, for the steps
        after (``_take_out``, ``_fill``). Starts two pages above where the stacks began last time,
        unless that page already shows one of them."""
        picker = self._picker
        stacks: list[Stack] = []
        pages: dict[tuple[int, int], int] = {}
        badged: list[int] = []

        def visit(observation: Observation) -> bool:
            top = self._top(observation)
            found = [cell for cell in picker.cells(observation, {choice.name}, choice.candidates, counts=True)
                     if cell.name == choice.name]
            for cell in found:
                key = (cell.stars, cell.rank, cell.count)
                if key not in stacks:
                    stacks.append(key)
                if top is not None:
                    pages.setdefault((cell.stars, cell.rank), top)
            if held is not None and top is not None and not badged:
                for _, stack in picker.badges(observation):
                    guess = picker.slot_icon(observation, stack, choice.candidates)
                    if guess.name == held and guess.sure:
                        badged.append(top)
                        break
            return bool(stacks) and not found

        def clear(observation: Observation) -> bool:
            return picker.at_top(observation) or not any(
                cell.name == choice.name for cell in picker.cells(observation, {choice.name}, choice.candidates))

        def restart() -> None:
            stacks.clear()
            pages.clear()
            badged.clear()

        self._walk_picker(visit, self._first_pages.get((choice.name, tab)), before=2, first=clear, restart=restart)
        for (stars, rank), top in pages.items():
            self._stack_pages[(choice.name, tab, stars, rank)] = top
        if pages:
            self._first_pages[(choice.name, tab)] = min(pages.values())
        if held is not None and badged:
            self._badge_pages[(held, tab)] = badged[0]
        return stacks

    def _take_out(self, center: tuple[int, int], others: Sequence[tuple[int, int]], held: str,
                  accepts: Sequence[str], tab: int) -> str | None:
        """Take every unit out of the active slot through the badges of ``held``'s stacks, from
        the page the survey saw one on when it did."""
        picker = self._picker
        problem: list[str] = []

        def visit(observation: Observation) -> bool:
            observation, placed = self._read_placed(center)
            if placed is None:
                problem.append("读不到槽位里的数量")
                return True
            if placed == 0:
                return True
            for _ in range(STALE_LOOKS + 1):
                done = take(observation, placed)
                if done is not None:
                    return done
                # A click went stale: nothing went out. Find the badges again on a new picture.
                observation, placed = self._read_placed(center)
                if placed is None:
                    problem.append("读不到槽位里的数量")
                    return True
                if placed == 0:
                    return True
            raise DetectionFailed("取出槽位里的食材时画面一再过期，没有按旧画面继续点。")

        def take(observation: Observation, placed: int) -> bool | None:
            """Click the badges of ``held``'s stacks on ``observation``. True: done (or a problem),
            False: the page holds no more of the slot's units, None: a click went stale."""
            # The badge covers a corner of its stack's icon: name such a stack by a whole-icon match.
            mine = []
            for minus, stack in picker.badges(observation):
                guess = picker.slot_icon(observation, stack, accepts)
                if guess.name == held and guess.sure:
                    mine.append(minus)
            for minus in mine:
                # The cursor stays on the badge after a click and can hide it: keep clicking the
                # same point while the active slot's count goes down.
                for _ in range(MAX_BATCH + 1):
                    before = placed
                    others_before = [self._units(observation, other) for other in others]
                    if picker.click(observation, minus).stale:  # decided on the latest picture
                        return None
                    observation, now = self._read_placed(center)
                    if now is None:
                        problem.append("读不到槽位里的数量")
                        return True
                    placed = now
                    if placed == 0:
                        return True
                    if placed < before:
                        continue
                    if any(old is not None and new is not None and new < old for old, new in
                           zip(others_before, (self._units(observation, other) for other in others))):
                        problem.append(f"「{held}」也放在别的槽位里，减少的是别的槽位")
                        return True
                    break  # this stack holds none of the active slot's units
            return False

        self._walk_picker(visit, self._badge_pages.pop((held, tab), None))
        if problem:
            return problem[0]
        _, placed = self._read_placed(center)
        return None if placed == 0 else f"没能把「{held}」从槽位里拿出来"

    def _fill(self, center: tuple[int, int], choice: SlotChoice, count: int, stacks: Sequence[Stack],
              room: dict[int | None, int], tab: int = 0) -> tuple[int, list[tuple[Stack, int, int]]]:
        """Click the stacks in order, each looked for from the page the survey saw it on, and ``+``
        until the slot holds ``count``, taking no more from a stack than its pool (star level) has
        ``room`` for; ``room`` is brought down by what goes in. Returns the units in the slot and,
        for each stack that gave some, the units it gave and the most it could give."""
        picker = self._picker
        used: list[tuple[Stack, int, int]] = []
        _, placed = self._read_placed(center)
        for stack in stacks:
            if placed is None or placed >= count:
                break
            level = choice.reserve.pool(stack[0])
            could = min(stack[2] or 0, room.get(level, 0))
            if could <= 0:
                continue
            limit = min(count, placed + could)

            def find(observation: Observation, stack: Stack = stack) -> tuple[int, int] | None:
                same = [cell for cell in picker.cells(observation, {choice.name}, choice.candidates, counts=True)
                        if cell.name == choice.name and (cell.stars, cell.rank) == stack[:2]]
                # Two stacks can share stars and quality; their counts tell them apart.
                return min(same, key=lambda cell: cell.count != stack[2]).center if same else None

            def visit(observation: Observation, limit: int = limit) -> bool:
                if find(observation) is not None:
                    _, held = self._read_placed(center)
                    if held is None or held >= limit:
                        return True
                    _, point = picker.click_found(observation, find, delay=0.35)  # aimed again when stale
                    if point is None:
                        return False  # gone from this picture: look on
                    fresh, held = self._read_placed(center)
                    bar = picker.popup(fresh)
                    # "+" in runs: as many as the slot still needs, read once after each run; a run
                    # that fell short is made up by the next (at most ``PLUS_RUNS``).
                    runs = looks = 0
                    while runs < PLUS_RUNS and looks <= PLUS_STALE_LOOKS:
                        if held is None or held >= limit or bar is None:
                            break
                        if runs:
                            self._stove.log(f"选料连点「+」后槽位里是 {held} 个，要 {limit} 个，补点第 {runs + 1} 轮。")
                        step = held
                        stale = picker.press(fresh, bar.plus, limit - held).stale  # decided on the latest picture
                        fresh, held = self._read_placed(center)
                        if stale:
                            looks += 1
                            bar = picker.popup(fresh)  # nothing went out: aim again on the new picture, or stop
                            continue
                        runs += 1
                        if held == step:
                            break  # this stack has no more
                    return True
                return False

            if not self._walk_picker(visit, self._stack_pages.get((choice.name, tab, stack[0], stack[1]))):
                self._stove.log(f"选料时列表里没再找到盘点时看到的「{choice.name}」{stack[0]}★ 那一格"
                                f"（{stack[2]} 个），换下一格。")
                picker.diagnostic(f"指定食材：没再找到「{choice.name}」{stack[0]}★", self._stove.observe(),
                                  {"want": choice.name, "stack": list(stack), "stacks": [list(s) for s in stacks]})
            _, after = self._read_placed(center)
            if after is not None and after > placed:
                room[level] = room.get(level, 0) - (after - placed)
                used.append((stack, after - placed, could))
            placed = after
        return placed or 0, used


def _pool_key(name: str, level: int | None) -> str:
    """The round's ``budget`` key for what one star level of ``name`` may still give (``level``
    None: every level together); the plain name holds the units read first."""
    return f"{name}#{'*' if level is None else level}"


def _reserve_text(reserve: Reserve, stock: Stock) -> str:
    """The reserve against the stock, for a stop reason: per star level, e.g. ``只用 1★：1★ 共
    207 个、留 300 个、可用 0 个``; the old format as every level together."""
    if not reserve.by_star:
        return f"共 {stock.total} 个，要保留 {reserve.total} 个"
    levels = "；".join(pool.describe() for pool in stock.pools)
    if reserve.stars is not None:
        return "只用 " + "、".join(f"{stars}★" for stars in reserve.stars) + f"：{levels}"
    return levels


def _reserve_unread(name: str, reserve: Reserve, stock: Stock) -> str:
    """Why a reserve cannot be checked: a count it needs did not read."""
    if not reserve.by_star:
        return f"读不清「{name}」每一格的库存数量，无法核对要保留的 {reserve.total} 个"
    pool = next(pool for pool in stock.pools if pool.total is None and pool.keep > 0)
    level = f"{pool.stars}★ " if pool.stars else ""
    return f"读不清「{name}」{level}每一格的库存数量，无法核对{'这一级' if level else ''}要保留的 {pool.keep} 个"
