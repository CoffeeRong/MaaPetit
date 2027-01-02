"""One optional progress window for one scan. The task report and account writes never depend on it."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from itertools import islice
from typing import Any

from maapetit.agent.img_types import Frame
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.layers.task import MAX_OVERLAY_PICTURES, Task

REFRESH = 0.15  # seconds on the task clock, without a timer thread or a wait


class ScanProgress:
    """Keep only the latest update between repaints. A new snapshot replaces all previous pictures."""

    def __init__(self, task: Task, draw: Callable[..., None] | None):
        self._task, self._draw = task, draw
        self._next = 0.0
        self._has_images = False
        self._pending: tuple[str, Sequence[Frame]] | None = None

    @property
    def enabled(self) -> bool:
        return self._draw is not None

    def __call__(self, text: str, images: Sequence[Frame] = (), *, force: bool = False) -> None:
        if self._draw is None:
            return
        self._pending = text, tuple(images[-MAX_OVERLAY_PICTURES:])
        now = self._task.now()
        if force or now >= self._next or self._has_images != bool(images):
            self.flush()
            self._next = now + REFRESH

    def flush(self) -> None:
        if self._draw is not None and self._pending is not None:
            self._draw(*self._pending)
            self._has_images = bool(self._pending[1])
            self._pending = None

    def cells(self, heading: str, detail: str, pending: dict[Any, Frame | None], *,
              extra: str = "", force: bool = False) -> None:
        """The task has already decided which slots remain open. Never retain full pages here."""
        if not self.enabled:
            return
        newest = (image for image in reversed(pending.values()) if image is not None)
        images = tuple(islice(newest, MAX_OVERLAY_PICTURES))
        if pending:
            review = f"待核对 {len(pending)} 格"
            detail += f"\n{extra} · {review}" if extra else f" · {review}"
        elif extra:
            detail += " · " + extra
        self(f"{heading}\n{detail}", images[::-1], force=force)


@contextmanager
def scan_progress(task: Task, params: Mapping[str, Any]) -> Generator[ScanProgress, None, None]:
    """Omitted on older clients. Turning it off avoids even creating a native window."""
    if params.get("scan_overlay", True) is not True:
        yield ScanProgress(task, None)
        return
    with task.overlay() as draw:
        progress = ScanProgress(task, draw)
        try:
            yield progress
        except MacroFailed:
            progress.flush()
            raise
        else:
            progress.flush()
