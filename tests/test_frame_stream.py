import ctypes
import mmap
import struct
import sys
from ctypes import wintypes
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import numpy as np
import pytest

from maapetit.agent import frame_stream as stream
from maapetit.agent.frame_stream import ReadFrame, StreamStatus


def test_input_advances_watermark(monkeypatch):
    exchange = Mock(side_effect=[7, 19, 22])
    pixels = np.zeros((4, 6, 3), dtype=np.uint8)
    read = ReadFrame(exchange, pixels.copy)
    first = read.borrow()
    pixels.fill(42)
    monkeypatch.setattr("time.perf_counter_ns", lambda: 1500)
    read.after_input()
    assert np.all(read.borrow() == 42)
    assert np.all(first == 0)
    assert np.all(read.borrow() == 42)
    assert [call.args[0] for call in exchange.call_args_list] == [0, 15, 19]


@pytest.mark.parametrize("tail", [OSError("host lost"), -1, 4, 5])
def test_disconnected_stream_stays_closed(tail):
    exchange = Mock(side_effect=[5, tail])
    read = ReadFrame(exchange, np.zeros((1, 1, 3), dtype=np.uint8).copy)
    assert read.borrow() is not None
    assert read.borrow_new() is StreamStatus.DISCONNECTED
    assert read.borrow() is None
    assert exchange.call_count == 2


def test_quiet_window_resumes_without_reusing_pixels_or_losing_watermark():
    exchange = Mock(side_effect=[7, 0, 11])
    pixels = np.zeros((1, 1, 3), dtype=np.uint8)
    read = ReadFrame(exchange, pixels.copy)
    assert np.all(read.borrow() == 0)
    assert read.borrow_new() is StreamStatus.QUIET
    pixels.fill(42)
    assert np.all(read.borrow() == 42)
    assert [call.args[0] for call in exchange.call_args_list] == [0, 7, 7]


def controller(name):
    return SimpleNamespace(
        info={
            "type": "custom",
            "hwnd": 123,
            "frame_stream": name,
            "screencap_method": stream.MaaWin32ScreencapMethodEnum.FramePool,
        },
        resolution=(3840, 2160),
    )


def test_missing_subscription_uses_controller_and_propagates_task_error(monkeypatch):
    monkeypatch.setattr(stream, "sys", SimpleNamespace(platform="win32"))
    with (
        pytest.raises(OSError, match="task"),
        stream.frame_stream(controller(None), (3, 2)) as read,
    ):
        assert read is None
        raise OSError("task")


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 kernel events")
def test_event_handoff_exclusive_reader_and_reconnect():
    name = "Local\\MaaPetitFrames-v4-" + uuid4().hex
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = k.OpenEventW.restype = k.OpenMutexW.restype = (
        wintypes.HANDLE
    )
    k.CloseHandle.argtypes = k.SetEvent.argtypes = (wintypes.HANDLE,)
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    request = k.CreateEventW(None, False, False, name)
    assert request

    def serve(width):
        assert k.WaitForSingleObject(request, 3000) == 0
        ready = k.OpenEventW(2, False, name + "-ready")
        owner = k.OpenMutexW(0x100000, False, name + "-owner")
        assert ready and owner
        with mmap.mmap(-1, 40, tagname=name + "-image") as buf:
            for after in range(0, 102, 17):
                if after:
                    assert k.WaitForSingleObject(request, 3000) == 0
                assert struct.unpack_from("<IIIIqq", buf) == (
                    3840,
                    2160,
                    width,
                    2,
                    after,
                    -2,
                )
                mapping_id, = struct.unpack_from("<Q", buf, 32)
                with mmap.mmap(-1, width * 6, tagname=f"{name}-image-{mapping_id:016x}") as images:
                    images[:3] = bytes([after, 2, 3])
                struct.pack_into("<q", buf, 24, after + 17)
                assert k.SetEvent(ready)
            assert k.WaitForSingleObject(owner, 3000) == 0
        assert k.ReleaseMutex(owner)
        k.CloseHandle(owner)
        assert k.SetEvent(ready)
        k.CloseHandle(ready)

    try:
        retained = []
        for width in (3, 1024):
            ctypes.set_last_error(183)
            with stream.frame_stream(controller(name), (width, 2)) as read:
                assert read
                with stream.frame_stream(controller(name), (3, 2)) as duplicate:
                    assert duplicate is None
                worker = Thread(target=serve, args=(width,))
                worker.start()
                previous = None
                for after in range(0, 102, 17):
                    image = read.borrow()
                    assert image.shape == (2, width, 3)
                    assert image[0, 0].tolist() == [after, 2, 3]
                    assert not image.flags.writeable
                    if after:
                        assert image is previous
                    previous = image
                    retained.append(image[:1, :1].copy())
            worker.join()
            assert read.borrow() is None
        assert [roi[0, 0, 0] for roi in retained] == list(range(0, 102, 17)) * 2
    finally:
        k.CloseHandle(request)


def test_only_snapshots_without_pending_input_may_fall_back(monkeypatch):
    monkeypatch.setattr("time.perf_counter_ns", lambda: 1500)
    exchange = Mock(side_effect=[0, 0, 21, 0, -1])
    pixels = np.zeros((1, 1, 3), dtype=np.uint8)
    read = ReadFrame(exchange, lambda: pixels)
    assert read.borrow() is None
    read.after_input()
    with pytest.raises(TimeoutError):
        read.borrow()
    assert read.borrow() is pixels
    assert read.borrow() is None
    read.after_input()
    with pytest.raises(OSError, match="断开"):
        read.borrow()
