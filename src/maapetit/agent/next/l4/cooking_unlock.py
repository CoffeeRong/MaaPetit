"""自动做菜（重构版）的「探索」目标: cook a dish the game has not learned yet once, on its own
探索菜肴 page (a dish from the recipe list) or in free cooking (a 什锦 dish).

(The code says unlock; the user-facing word is 探索, as the game's 探索菜肴 button, since 解锁
is what the cooking level does to a recipe.)

Before the screen is touched, the account record and the catalog say whether to go at all: a
dish recorded as learned needs nothing, and one with a slot that needs a quality beyond
「食材品质范围」, or that the inventory record has nothing usable for, is skipped with that
reason. Such a dish is still looked up when the entry has portions to cook after (the record
may be behind the game). Otherwise it is looked up in the recipe list, 待掌握 cards first from
the bottom up:

- shown with 开始烹饪 or 食材不足: the game knows it already. It is recorded as unlocked and
  nothing is cooked for it.
- shown with 探索菜肴: that button opens the dish's own page, whose tray is free cooking's, and
  one cook there (``FreeCookMacros.explore``) takes the cheapest ingredients in range. The page
  makes only this dish, so no rival can claim the set. It is recorded as unlocked only when a
  result page names it or, when the pages were missed, when the recipe list shows 开始烹饪 for
  it afterwards.
- not in the list (locked by level, or a secret recipe not obtained yet): skipped. Like the
  stable 菜谱探索, a recipe the list does not show is never tried, so nothing is spent on it.

A free-cooking-only dish (the 什锦 ones, category ``free``) is in no list: it is tried in free
cooking straight away, unless the handbook collection in the record has it, and counts as
explored only when a result page names it. Other dishes outside the list (奇迹盛宴, 神秘料理)
cannot be explored this way and are skipped.

Slot data (tool, per-slot quality, label and candidates) come from the game catalog
(``cuisine_catalog``), as the plan's do. Rivals (only a free cooking dish has them) follow ``recipe_inventory.alternative_recipes``
at a58ae498: specific dishes outrank mixed ones, and among them a dish of the same or a higher
quality tier claims a set it also fits.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from maapetit.agent.cuisine_catalog import CuisineCatalog, Recipe, load_catalog
from maapetit.agent.next.l3 import (
    FreeCookMacros,
    FreeDish,
    FreeSlot,
    RecipeCatalogMacros,
    Reserve,
    Rival,
    SlotChoice,
    Stack,
    StoveMacros,
)
from maapetit.agent.task_control import TaskStopped

APPLIANCE_KEYS = ("pot", "oven", "juicer")
QUALITY_RANK = {"white": 0, "blue": 1, "purple": 2, "gold": 3}
SLOT_QUALITY = ("normal", "blue", "purple", "gold")
SLOT_QUALITY_NAMES = {"blue": "蓝色", "purple": "紫色", "gold": "金色"}
SLOT_LIMIT = 4  # the tray of free cooking and of a 探索菜肴 page takes four units
# What the selected card's action area says about a dish the game has learned.
LEARNED = ("cookable", "daily_full", "no_ingredients")
LISTED = ("simple", "signature", "banquet", "secret")  # the recipe list's tabs
FREE_ONLY = "free"  # dishes made only in free cooking
NOT_EXPLORABLE = "这类菜不在菜谱列表里，也不能在自由烹饪里试做（奇迹盛宴、神秘料理），没有尝试探索"
NOT_LISTED = "菜谱列表里没有找到，没有尝试探索（按等级解锁的菜要先到等级，秘制菜要先拿到食谱）"


def slot_ranks(requirement: str, limit: int) -> tuple[int, ...]:
    """Background ranks a slot accepts within the quality range (``recipe_inventory.slot_ranks``):
    a plain slot takes any up to ``limit``, a coloured one exactly its colour."""
    if requirement == "normal":
        return tuple(range(limit + 1))
    if requirement in SLOT_QUALITY:
        rank = SLOT_QUALITY.index(requirement)
        if rank <= limit:
            return (rank,)
    return ()


def _mixed(recipe: Recipe) -> bool:
    return any("veg_dish" in slot.accepts for slot in recipe.slots)


def _requirements(recipe: Recipe) -> list[str]:
    return [str(slot.quality) for slot in recipe.slots]


def _groups(recipe: Recipe) -> list[tuple[str, ...]]:
    """The candidates of each slot; empty when the catalog lists none for the dish."""
    if all(slot.names is None for slot in recipe.slots):
        return []
    return [slot.names or () for slot in recipe.slots]


Supply = Callable[[FreeSlot, Mapping[str, Reserve], int], bool | None]


def short_slot(dish: FreeDish, supply: Supply | None, max_stars: int) -> str:
    """The first slot the inventory record has nothing usable for; "" when it cannot tell."""
    if supply is None:
        return ""
    keep = dict(dish.reserves)
    for index, slot in enumerate(dish.slots):
        if supply(slot, keep, max_stars) is False:
            shown = "、".join(slot.candidates[:4]) + ("等" if len(slot.candidates) > 4 else "")
            color = (SLOT_QUALITY_NAMES.get(SLOT_QUALITY[slot.ranks[0]], "")
                     if len(slot.ranks) == 1 and slot.ranks[0] > 0 else "")
            return (f"第 {index + 1} 格（{slot.label}）要{color}{shown}，库存记录里没有能用的"
                    "（品质、星级范围和保留数量都算上）；拿到后重新扫描库存再试")
    return ""


class UnlockData:
    """Tool, per-slot quality and slot candidates of every recipe, by recipe id (the catalog's
    ``Recipe``)."""

    def __init__(self, recipes: Mapping[str, Recipe]):
        self.recipes = recipes

    @classmethod
    def load(cls, catalog: CuisineCatalog | None = None) -> "UnlockData":
        """From the game catalog (the bundled one by default)."""
        return cls((catalog or load_catalog()).recipes)

    def rivals(self, name: str) -> tuple[Rival, ...]:
        dish = self.recipes[name]
        own = _groups(dish)
        tier = max((SLOT_QUALITY.index(q) for q in _requirements(dish) if q in SLOT_QUALITY), default=0)
        mixed = _mixed(dish)
        found = []
        for other, recipe in self.recipes.items():
            groups = _groups(recipe)
            if other == name or not groups or len(groups) != len(own):
                continue
            if recipe.appliance != dish.appliance:
                continue
            other_mixed = _mixed(recipe)
            if not mixed and other_mixed:
                continue  # a specific dish outranks a mixed one
            requirements = _requirements(recipe)
            if len(requirements) != len(groups) or not all(q in SLOT_QUALITY for q in requirements):
                continue
            if (mixed and not other_mixed) or max(SLOT_QUALITY.index(q) for q in requirements) >= tier:
                found.append(Rival(other, tuple((frozenset(group), slot_ranks(q, 3))
                                                for group, q in zip(groups, requirements))))
        return tuple(found)

    def dish(self, name: str, tab: Callable[[str], int], max_rank: int, choices: Sequence[SlotChoice] = (),
             keep: Mapping[str, Reserve] | None = None, *,
             slot_limit: int = SLOT_LIMIT) -> tuple[FreeDish | None, str]:
        """What free cooking needs to make ``name``, or None and why it cannot. A slot with
        ingredients chosen in the plan takes only those; ``keep`` is the reserve by name (per
        star level, with a star range of its own), honoured by every slot here, since the task
        picks every ingredient in free cooking."""
        recipe = self.recipes.get(name)
        groups = _groups(recipe) if recipe is not None else []
        if recipe is None or not groups:
            return None, "缺少这道菜的槽位资料"
        if recipe.appliance not in APPLIANCE_KEYS:
            return None, "缺少这道菜的厨具资料"
        if len(groups) > slot_limit:
            return None, f"最多放 {slot_limit} 份食材，这道菜要 {len(groups)} 格"
        chosen = {choice.index: choice.names for choice in choices}
        free_slots = []
        for index, (slot, group) in enumerate(zip(recipe.slots, groups)):
            requirement = str(slot.quality)
            ranks = slot_ranks(requirement, max_rank)
            if not ranks:
                color = SLOT_QUALITY_NAMES.get(requirement, requirement)
                return None, f"第 {index + 1} 格要{color}食材，超出「食材品质范围」"
            candidates = chosen[index] if index in chosen else tuple(dict.fromkeys(group))
            free_slots.append(FreeSlot(slot.label or f"第 {index + 1} 格", candidates, ranks))
        names = sorted({candidate for slot in free_slots for candidate in slot.candidates})
        reserve = {name: kept for name, kept in (keep or {}).items() if not kept.empty}  # an empty one would hide a choice's
        for choice in choices:
            reserve.setdefault(choice.name, choice.reserve)
        return FreeDish(name, recipe.appliance, tuple(free_slots), tuple((n, tab(n)) for n in names),
                        self.rivals(name),
                        tuple((n, reserve[n]) for n in names if n in reserve and not reserve[n].empty)), ""


@dataclass(frozen=True)
class UnlockOutcome:
    """``unlocked``: learned by this cook. ``already``: the game knew it. ``skipped``: not
    unlocked (said why). ``stop``: the plan cannot go on. ``used``: the units the cook that taught
    the dish spent, for ``run_plan`` to take off the inventory record; empty otherwise (a failed
    探索 spends nothing)."""

    status: Literal["unlocked", "already", "skipped", "stop"]
    text: str
    stop_reason: str = ""
    used: tuple[Stack, ...] = ()


class Unlocker:
    """The 探索 step of one plan entry, over the plan's recipe list and stove macros.

    ``record`` writes a dish the game knows into the account record, with True when this run's
    cook taught it (proficiency 入门, collected in the handbook). ``learned`` says whether the
    account record has the dish as learned; ``supply`` whether the inventory record has a unit
    for a slot (False only when it is sure there is none); ``stock`` the record's units for a
    dish, to plan from without reading the list first (None: read the screen)."""

    def __init__(self, catalog: RecipeCatalogMacros, free: FreeCookMacros, stove: StoveMacros,
                 data: UnlockData, record: Callable[[str, bool], None], *,
                 learned: Callable[[str], bool] | None = None,
                 supply: Supply | None = None,
                 collected: Callable[[str], bool | None] | None = None,
                 stock: Callable[[FreeDish, int], Mapping[Stack, int] | None] | None = None):
        self._catalog = catalog
        self._free = free
        self._stove = stove
        self._data = data
        self._record = record
        self._learned = learned
        self._supply = supply
        self._collected = collected
        self._stock = stock

    def _short(self, dish: FreeDish, max_stars: int) -> str:
        return short_slot(dish, self._supply, max_stars)

    def _mark(self, name: str, explored: bool = False) -> str:
        """Write the dish into the account record; the note to add when that failed."""
        try:
            self._record(name, explored)
        except TaskStopped:
            raise
        except (OSError, RuntimeError, ValueError) as error:  # a lost record must not end the plan
            self._stove.log(f"「{name}」已探索，但写入料理记录失败（{type(error).__name__}）。")
            return "，写入料理记录失败"
        return ""

    def _free_only(self, name: str, *, tab: Callable[[str], int], max_quality: str, max_stars: int,
                   choices: Sequence[SlotChoice], keep: Mapping[str, Reserve] | None) -> UnlockOutcome:
        """A dish made only in free cooking: no list to look it up in or to confirm it by."""
        stove = self._stove
        known = self._collected(name) if self._collected is not None else False
        if known:
            return UnlockOutcome("already", "图鉴收集里已经有了，不用探索")
        if known is None:
            # Without the collection a success could not be written down, and the next run would
            # cook it again: only explore it once the collection is known.
            stove.log(f"「{name}」没有探索：料理记录还没有图鉴收集（没同步过万象收藏），先在工作台同步再探索什锦菜。")
            return UnlockOutcome("skipped", "没有探索：料理记录还没有图鉴收集，先同步万象收藏")
        max_rank = QUALITY_RANK.get(max_quality, 1)
        dish, why = self._data.dish(name, tab, max_rank, choices, keep)
        if dish is not None:
            why = self._short(dish, max_stars)
        if dish is None or why:
            stove.log(f"「{name}」没有探索：{why}")
            return UnlockOutcome("skipped", f"没有探索：{why}")
        stove.log(f"「{name}」只能在自由烹饪里做，直接到自由烹饪做一份来探索。")
        self._free.enter()
        result = self._free.unlock(dish, max_stars=max_stars, allow_hq=max_rank >= 2,
                                   stock=self._record_stock(dish, max_stars))
        used = "、".join(unit.describe() for unit in result.used)
        if result.outcome == "unlocked":
            return UnlockOutcome("unlocked", f"探索成功（自由烹饪用了{used}）" + self._mark(name, True),
                                 used=result.used)
        if result.outcome == "skipped":
            return UnlockOutcome("skipped", f"没有探索：{result.reason}")
        # No list confirms it: a cook of a dish the game knew shows no 探索成功 page either.
        return UnlockOutcome("skipped", f"用{used}做了一次自由烹饪，但没有看到探索成功：{result.reason}"
                                        "（游戏如果早就会做这道菜，也是这样；库存记录没有扣）")

    def _record_stock(self, dish: FreeDish, max_stars: int) -> Mapping[Stack, int] | None:
        """The inventory record's units for ``dish``, when it can plan alone (else the screen)."""
        try:
            return self._stock(dish, max_stars) if self._stock is not None else None
        except TaskStopped:
            raise
        except (OSError, RuntimeError, ValueError):  # the screen can still be read
            return None

    def run(self, name: str, category: str, names: Collection[str], *,
            tab: Callable[[str], int], max_quality: str, max_stars: int,
            choices: Sequence[SlotChoice] = (), keep: Mapping[str, Reserve] | None = None,
            then_cook: bool = False) -> UnlockOutcome:
        """``then_cook``: the entry has portions to cook after, so a dish the checks before the
        screen rule out is still looked up (the game may know it already)."""
        catalog, stove = self._catalog, self._stove
        if category == FREE_ONLY:
            return self._free_only(name, tab=tab, max_quality=max_quality, max_stars=max_stars,
                                   choices=choices, keep=keep)
        if category not in LISTED:
            return UnlockOutcome("skipped", NOT_EXPLORABLE)
        if self._learned is not None and self._learned(name):
            return UnlockOutcome("already", "料理记录里已经学会，不用探索")
        max_rank = QUALITY_RANK.get(max_quality, 1)
        dish, why = self._data.dish(name, tab, max_rank, choices, keep)
        if dish is not None:
            why = self._short(dish, max_stars)
        if why and not then_cook:
            stove.log(f"「{name}」没有探索：{why}")
            return UnlockOutcome("skipped", f"没有探索：{why}")
        catalog.enter_catalog()
        if not catalog.select_dish(name, category, names, pending=True):
            return UnlockOutcome("skipped", NOT_LISTED)
        status = stove.dish_status()
        if status is None:
            return UnlockOutcome("stop", "烹饪界面已关闭", "cooking_ui_closed")
        if status in LEARNED:
            return UnlockOutcome("already", "已经学会，记入料理记录" + self._mark(name))
        if status != "unlearned":
            return UnlockOutcome("skipped", "菜谱卡片的状态没看清，没有尝试探索")
        if dish is None or why:
            stove.log(f"「{name}」没有探索：{why}")
            return UnlockOutcome("skipped", f"没有探索：{why}")
        # A listed dish is cooked on its own 探索菜肴 page: the game knows the dish there, so no
        # rival can claim the set, and every slot count fits.
        stove.log(f"「{name}」还没学会，点「探索菜肴」在它的探索页做一份。")
        if not self._free.open_explore():
            return UnlockOutcome("skipped", "没能打开这道菜的「探索菜肴」页面，没有尝试探索")
        dish = replace(dish, rivals=())
        result = self._free.explore(dish, max_stars=max_stars, allow_hq=max_rank >= 2,
                                    stock=self._record_stock(dish, max_stars))
        used = "、".join(unit.describe() for unit in result.used)
        if result.outcome == "unlocked":
            return UnlockOutcome("unlocked", f"探索成功（用了{used}）" + self._mark(name, True),
                                 used=result.used)
        if result.outcome == "skipped":
            return UnlockOutcome("skipped", f"没有探索：{result.reason}")
        # One cook went through without a page naming the dish: the recipe list has the last word.
        catalog.enter_catalog()
        if catalog.select_dish(name, category, names) and stove.dish_status() in LEARNED:
            return UnlockOutcome("unlocked", f"探索成功（{result.reason}，菜谱列表里已经能做）" + self._mark(name, True),
                                 used=result.used)
        return UnlockOutcome("skipped", f"用{used}做了一次，但没有确认探索成功：{result.reason}")
