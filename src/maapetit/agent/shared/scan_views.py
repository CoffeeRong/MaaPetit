"""Other views of a single, already identified slot and anonymous counts of scan results."""

from dataclasses import dataclass, field
from typing import Literal

from maapetit.agent.performance import count


@dataclass(slots=True)
class Alternate[T]:
    """Keep just one extra view. The caller establishes identity and ranks eligible views.

    The first eligible view wins ties. Do not compare arrays for equality or count the same
    picture as independent evidence. This choice never discards a value already read.
    """

    primary: T
    other: T | None = field(default=None, init=False)
    _rank: int = field(default=0, init=False)

    def offer(self, view: T, rank: int) -> None:
        if view is self.primary or view is self.other:
            return
        if self.other is None or rank > self._rank:
            self.other, self._rank = view, rank


type Field = Literal["bag.name", "bag.count", "bag.stars", "ingredient.stack", "recipe.grade",
                     "album.name", "neighbor.profile"]


def record(field: Field, *, initial: bool, resolved: bool, conflict: bool = False, rechecked: bool = False) -> None:
    """Once per logical field, after reconciliation. Rechecks are a subset, not a fifth outcome."""
    prefix = f"scan.{field}."
    if conflict:
        outcome = "conflict"
    elif not resolved:
        outcome = "unknown"
    else:
        outcome = "direct" if initial else "recovered"
    count(prefix + outcome)
    if rechecked:
        count(prefix + "rechecked")
