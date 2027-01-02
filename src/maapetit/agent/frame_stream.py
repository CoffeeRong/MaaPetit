"""Demand-driven frames from the current controller's capture service."""

from __future__ import annotations

import ctypes
import logging
import mmap
import re
import secrets
import struct
import sys
import time
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from enum import Enum, auto
from typing import TYPE_CHECKING

import numpy as np
from maa.define import MaaWin32ScreencapMethodEnum

from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.controller import is_win32_controller_info

if TYPE_CHECKING:
    from maa.controller import Controller


_log = logging.getLogger(__name__)
# stream.rs: source width/height, target width/height, QPC threshold, reply, mapping id.
_HEADER = struct.Struct("<IIIIqqQ")
_EVENT_MODIFY_STATE = 0x0002
_ERROR_ALREADY_EXISTS = 183


class StreamStatus(Enum):
    QUIET = auto()
    DISCONNECTED = auto()


class InputFrameQuiet(TimeoutError):
    """The subscription is live but has not observed the last input yet."""


class ReadFrame:
    """Single-reader frame stream.

    A borrowed view expires on the next request. Copy the required region
    before submitting work or keeping pixels across an input.
    """

    def __init__(self, exchange: Callable[[int], int], take: Callable[[], Frame]):
        self._exchange: Callable[[int], int] | None = exchange
        self._take: Callable[[], Frame] | None = take
        self._after = 0
        self._awaiting_input_frame = False

    def close(self) -> None:
        self._exchange = self._take = None

    def after_input(self) -> None:
        # WGC SystemRelativeTime uses 100 ns QPC ticks.
        self._after = max(self._after, time.perf_counter_ns() // 100)
        self._awaiting_input_frame = True

    def borrow_new(self) -> Frame | StreamStatus:
        if self._exchange is None or self._take is None:
            return StreamStatus.DISCONNECTED
        try:
            stamp = self._exchange(self._after)
            if stamp == 0:
                return StreamStatus.QUIET
            if stamp <= self._after:
                raise OSError(f"invalid or disconnected frame stream (stamp={stamp})")
        except OSError as error:
            self.close()
            _log.warning("WGC subscription ended, reverting to controller: %s", error)
            return StreamStatus.DISCONNECTED
        self._after = stamp
        self._awaiting_input_frame = False
        return self._take()

    def borrow(self) -> Frame | None:
        # Runtime.capture requires a snapshot even for a static window.
        # A quiet stream remains subscribed for the next request.
        result = self.borrow_new()
        if isinstance(result, StreamStatus):
            # Controller snapshots have no capture stamp. Never pass one off
            # as evidence of an input that this subscription has yet to see.
            if self._awaiting_input_frame:
                if result is StreamStatus.QUIET:
                    raise InputFrameQuiet("输入后未收到新画面")
                raise OSError("输入后截图订阅已断开")
            return None
        return result


def _subscribe(
    stack: ExitStack, name: str, source: tuple[int, int], target: tuple[int, int]
) -> ReadFrame:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = (
        wintypes.LPVOID,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD

    request = kernel.OpenEventW(_EVENT_MODIFY_STATE, False, name)
    if not request:
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(kernel.CloseHandle, request)
    ctypes.set_last_error(0)
    ready = kernel.CreateEventW(None, False, False, name + "-ready")
    error = ctypes.get_last_error()
    if not ready:
        raise ctypes.WinError(error)
    stack.callback(kernel.CloseHandle, ready)
    if error == _ERROR_ALREADY_EXISTS:
        raise OSError("controller already has a frame subscriber")

    # The entering thread owns the mutex until context exit. Windows also
    # wakes the host on abandonment if the thread or process dies.
    owner = kernel.CreateMutexW(None, True, name + "-owner")
    error = ctypes.get_last_error()
    if not owner:
        raise ctypes.WinError(error)
    stack.callback(kernel.CloseHandle, owner)
    if error == _ERROR_ALREADY_EXISTS:
        raise OSError("previous frame subscription is still closing")
    attached = False

    def release() -> None:
        if not kernel.ReleaseMutex(owner):
            _log.warning("Failed to release frame subscription")
        elif attached and kernel.WaitForSingleObject(ready, 2000) != 0:
            _log.warning("Frame host did not acknowledge unsubscribe")

    stack.callback(release)
    width, height = target
    memory = stack.enter_context(mmap.mmap(-1, _HEADER.size, tagname=name + "-image"))
    mapping_id = secrets.randbits(64)
    size = width * height * 3
    # A distinct mapping per subscription prevents writes after reconnect.
    image_name = f"{name}-image-{mapping_id:016x}"
    mapping = mmap.mmap(-1, size, tagname=image_name)
    pixels = np.frombuffer(memoryview(mapping).toreadonly(), dtype=np.uint8).reshape(height, width, 3)
    _HEADER.pack_into(memory, 0, *source, *target, 0, -2, mapping_id)

    def exchange(after: int) -> int:
        nonlocal attached
        struct.pack_into("<qq", memory, 16, after, -2)
        if not kernel.SetEvent(request):
            raise ctypes.WinError(ctypes.get_last_error())
        # Bound a dead host, not the time between reads. SetEvent wakes us immediately.
        if kernel.WaitForSingleObject(ready, 2000) != 0:
            attached = False
            raise OSError("frame host did not respond")
        stamp = int(_HEADER.unpack_from(memory)[5])
        attached = stamp != -2  # untouched if the host could not map the image
        return stamp

    reader = ReadFrame(exchange, lambda: pixels)
    stack.callback(reader.close)
    return reader


@contextmanager
def frame_stream(
    controller: Controller, target: tuple[int, int]
) -> Generator[ReadFrame | None]:
    """Subscribe to a host capability. Other backends retain their controller API."""
    with ExitStack() as stack:
        reader = None
        try:
            info = controller.info if sys.platform == "win32" else None
            if (
                isinstance(info, dict)
                and is_win32_controller_info(info)
                and info.get("screencap_method")
                == MaaWin32ScreencapMethodEnum.FramePool
            ):
                name = info.get("frame_stream")
                if not isinstance(name, str) or not re.fullmatch(
                    r"Local\\MaaPetitFrames-v4-[0-9a-f]{32}", name
                ):
                    raise OSError("controller advertised no compatible frame stream")
                reader = _subscribe(stack, name, controller.resolution, target)
                _log.info("Using host WGC frame stream at %s", target)
        except (AttributeError, OSError, RuntimeError, ValueError) as error:
            stack.close()
            _log.warning("WGC subscription unavailable, using controller: %s", error)
        yield reader
