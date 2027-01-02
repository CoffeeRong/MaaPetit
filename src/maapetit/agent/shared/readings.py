"""Combining independent looks at one field of one object, after the caller established its identity."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field


@dataclass(slots=True)
class Agreement[T]:
    """An incremental reading for a slot that can reappear on later pages."""

    initial: T | None
    repeated: bool = field(default=False, init=False)
    conflict: bool = field(default=False, init=False)
    _later: T | None = field(default=None, init=False)

    def add(self, value: T | None) -> None:
        self.repeated = True
        if value is None or self.conflict:
            return
        if self.value is not None and self.value != value:
            self.conflict = True
        else:
            self._later = value

    @property
    def value(self) -> T | None:
        if self.conflict:
            return None
        return self.initial if self.initial is not None else self._later


def read_views[T, R](views: Sequence[T], read: Callable[[T], R]) -> Iterator[R]:
    """Read each referenced picture once, preserving the page order and the number of observations."""
    if len(views) < 2:
        for view in views:
            yield read(view)
        return
    results: dict[int, R] = {}
    for view in views:
        key = id(view)
        if key not in results:
            results[key] = read(view)
        yield results[key]


def agreed[T](readings: Iterable[T | None]) -> T | None:
    """A missing reading says nothing. Two different known values cannot be settled by repetition.

    The caller decides what counts as missing (a covered star, an unread number, etc.).
    Zero and False can be valid answers. Never combine different slots or different accounts.
    """
    values = iter(readings)
    result = Agreement(next(values, None))
    for reading in values:
        result.add(reading)
        if result.conflict:
            break
    return result.value
