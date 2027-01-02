"""Python types for the shared Rust inventory. All stock decisions run in maapetit-inventory."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Self, cast

from maapetit.agent.shared.inventory_native import InventoryError as InventoryError, Snapshot, now_us


def stock_time() -> int:
    """The time of an observation or action, to be taken when it happens. The host compares it with its own, so it is the host's clock."""
    return now_us()


@dataclass(frozen=True, slots=True)
class Number:
    count: int
    old: bool


@dataclass(frozen=True, slots=True)
class Level:
    count: int
    sure: bool


@dataclass
class Applied:
    done: dict[str, int] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)
    covered: set[str] = field(default_factory=set)
    review: set[str] = field(default_factory=set)

    def invalidated(self, names: Mapping[str, str]) -> set[str]:
        return {names[key] for key in self.covered | self.review}


@dataclass
class Observation:
    """The original time windows, plus the receipt of this attempt only."""
    observed: Mapping[str, tuple[int, int]]
    noted_us: int
    result: Applied = field(default_factory=Applied)


class Inventory:
    def __init__(self) -> None:
        self._native = Snapshot()

    @classmethod
    def load(cls, section: Any, balances: Mapping[str, Any], *, track: bool) -> Self:
        inventory = cls()
        inventory._native.call("load", section=section, balances=balances, track=track)
        return inventory

    @classmethod
    def parse(cls, section: Any) -> Self:
        if section is None:
            raise InventoryError("库存记录格式无效。")
        return cls.load(section, {}, track=False)

    def section(self) -> dict[str, Any]:
        return self._native.call("section")

    def commit(self, at: int) -> dict[str, Any] | None:
        """Return a validated section and write guards, without touching a file."""
        return self._native.call("commit", at=at)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Inventory) and self.section() == other.section()

    @property
    def complete(self) -> bool:
        return bool(self._native.call("complete"))

    @property
    def has_numbers(self) -> bool:
        return bool(self._native.call("has_numbers"))

    @property
    def numbers(self) -> dict[str, list[Number | None]]:
        rows = self._native.call("numbers")
        return {key: [None if n is None else Number(*n) for n in row] for key, row in rows.items()}

    @property
    def adjusted_us(self) -> dict[str, list[int]]:
        return cast(dict[str, list[int]], self._native.call("adjustments"))

    @property
    def calibrated_us(self) -> dict[str, list[int]]:
        return cast(dict[str, list[int]], self.section().get("calibrated_us", {}))

    def levels(self, material: str) -> list[Level]:
        return [Level(*pair) for pair in self._native.call("query", id=material)["levels"]]

    def standing(self, material: str) -> int | None:
        return cast(int | None, self._native.call("query", id=material)["standing"])

    def order(self, material: str, stars: int, start: int, end: int, *, reading: bool = False,
              cached: bool = False) -> Literal["apply", "covered", "review"]:
        result = self._native.call("order", id=material, star=stars, start=start, end=end, reading=reading, cached=cached)
        return cast(Literal["apply", "covered", "review"], result)

    def note_balance(self, material: str, stars: Iterable[int], end: int) -> None:
        self._native.call("note", id=material, stars=list(stars), end=end)

    def apply(self, how: Literal["read", "used", "maybe"], levels: Mapping[str, Mapping[int, int]],
              at: str | None = None, observation: Observation | None = None) -> list[str]:
        result = self._native.call("apply", event={
            "how": how, "levels": [(k, dict(row)) for k, row in levels.items()], "at": at,
            "observed": dict(observation.observed) if observation else {},
            "noted_us": observation.noted_us if observation else None,
        })
        if observation is not None:
            observation.result = Applied(dict(result["done"]), result["left_out"], set(result["covered"]), set(result["review"]))
        return cast(list[str], result["left_out"])

    def enter(self, material: str, levels: Mapping[int, int], at: str | None) -> None:
        if self.apply("read", {material: levels}, at):
            raise InventoryError("库存星级与食材不匹配。")

    def take(self, material: str, used: Mapping[int, int]) -> bool:
        return not self.apply("used", {material: used})

    def may_have_used(self, material: str, used: Mapping[int, int]) -> bool:
        return not self.apply("maybe", {material: used})


def clean_unresolved(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return Snapshot().call("clean", entries=list(entries))
