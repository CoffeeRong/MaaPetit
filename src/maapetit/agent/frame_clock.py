"""Bind a frame to its capture request within a single observation, without retaining pixel buffers."""
from __future__ import annotations

from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from weakref import ReferenceType, ref

from .img_types import Frame

type _Frames = deque[tuple[ReferenceType[Frame], int]]
_window: ContextVar[_Frames | None] = ContextVar("frame_clock", default=None)


@contextmanager
def capture_window() -> Generator[None]:
    token = _window.set(deque(maxlen=12))
    try:
        yield
    finally:
        _window.reset(token)


def remember_capture(image: Frame, stamp_ms: int) -> None:
    if (frames := _window.get()) is not None:
        frames.appendleft((ref(image), stamp_ms))


def captured_ms(image: Frame) -> int | None:
    if (frames := _window.get()) is not None:
        return next((stamp for handle, stamp in frames if handle() is image), None)
    return None


def snapshot(image: Frame) -> Frame:
    result = image.copy()
    if (stamp := captured_ms(image)) is not None:
        remember_capture(result, stamp)
    return result
