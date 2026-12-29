"""Opt-in, bounded motion evidence for the map navigator."""
from __future__ import annotations

from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
import time
from typing import Any

import cv2

from maapetit.agent.diagnostics import diagnostic_image, save_image
from maapetit.agent.file_io import write_json
from maapetit.agent.img_types import Frame
from maapetit.agent.runtime_paths import data_directory
from maapetit.paths import app_root


# A route owns this list for the duration of its input lease. Tests and
# legacy tasks may locate without an enclosing desktop session.
map_observations: ContextVar[list[dict[str, Any]] | None] = ContextVar("map_observations", default=None)


type _Searches = list[tuple[str, dict[str, int]]]
_passes: ContextVar[_Searches | None] = ContextVar("search_timing", default=None)


@contextmanager
def measure_search() -> Generator[_Searches]:
    """Collect all attempts within one observation, independent of video and debug settings."""
    timings: _Searches = []
    token = _passes.set(timings)
    try:
        yield timings
    finally:
        _passes.reset(token)


def _enabled() -> bool:
    config = data_directory(app_root()) / "config"
    try:
        prefs = json.loads((config / "maa_option.json").read_text("utf-8-sig"))
        if not isinstance(prefs, dict) or prefs.get("save_draw") is not True:
            return False
        client = json.loads((config / "mxu-MaaPetit.json").read_text("utf-8-sig"))
        if not isinstance(client, dict) or not isinstance(client.get("settings"), dict):
            return False
        return client["settings"].get("devMode") is True
    except (ValueError, OSError):
        return False


class MarkerEvidence:
    """Record the last visible label per zoom for the latest searches."""

    def __init__(self) -> None:
        self._pending: dict[str, Frame] = {}
        self._active = _enabled()

    def remember(self, frame: Frame, box: tuple[int, int, int, int], stage: str) -> None:
        if not self._active:
            return
        x, y, w, h = box
        left, top = max(0, x-60), max(0, y-30)
        right, bottom = min(frame.shape[1], x+w+60), min(frame.shape[0], y+h+100)
        try:
            crop, _ = diagnostic_image(frame, roi=(left, top, right-left, bottom-top))
            self._pending[stage] = crop.copy()
        except (ValueError, KeyError, OSError, cv2.error):
            return

    def save(self, reason: str, durations: dict[str, int] | None = None) -> None:
        if (samples := _passes.get()) is not None:
            samples.append((reason, dict(durations or {})))
        current = map_observations.get()
        stamp = time.time_ns()
        record = dict(unixMs=stamp // 1_000_000, reason=reason, elapsedMs=durations)
        if current is not None:
            current.append(record)
            del current[:-12]
        if not self._active or not _enabled():
            return
        folder = data_directory(app_root()) / "debug" / "map-location"
        try:
            # Fixed slots cap recurring failures without deleting other files.
            slot = stamp // 1_000_000 % 24
            record["slot"] = slot
            for stage, crop in self._pending.items():
                save_image(folder / f"{slot:02d}-{stage}.png", crop, full_frame=False)
            write_json(folder / f"{slot:02d}.json", {**record, 'stages': list(self._pending)})
        except (OSError, ValueError, cv2.error):
            return


class NavigationFrames:
    """Buffer only in memory during input. Persist masked frames once stationary."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._pending: deque[tuple[int, int, str, Frame]] = deque(maxlen=4)
        self._index: dict[int, dict[str, Any]] = {}
        self._total = 0
        self._last_ms: int | None = None
        self._failed = False

    @classmethod
    def open(cls, run: Path | None) -> NavigationFrames | None:
        if run is None:
            return None
        return cls(run / "frames") if _enabled() else None

    def remember(self, stage: str, frame: Frame | None, mono_ms: int) -> None:
        if self._failed or frame is None or not frame.size:
            return
        if stage == "Moving" and self._last_ms is not None and mono_ms - self._last_ms < 250:
            return
        self._last_ms = mono_ms
        self._pending.append((mono_ms, time.time_ns() // 1_000_000, stage, frame.copy()))

    def flush(self) -> None:
        if self._failed or not self._pending:
            return
        try:
            while self._pending:
                mono, wall, stage, frame = self._pending.popleft()
                # Keep the first twelve and latest 48, even for long patrols.
                index = self._total if self._total < 12 else 12 + (self._total - 12) % 48
                name = f"{index:02d}.jpg"
                save_image(self._folder / name, frame)
                self._index[index] = dict(file=name, monoMs=mono, unixMs=wall, stage=stage, seq=self._total)
                self._total += 1
            write_json(self._folder / "index.json", sorted(self._index.values(), key=lambda item: item["seq"]))
        except (OSError, ValueError, KeyError, cv2.error):
            self._pending.clear()
            self._failed = True
