"""Opt-in, bounded motion evidence for the map navigator."""
from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import time
from typing import Any

import cv2

from maapetit.agent.diagnostics import save_image
from maapetit.agent.file_io import write_json
from maapetit.agent.img_types import Frame
from maapetit.agent.runtime_paths import data_directory
from maapetit.paths import app_root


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
        config = data_directory(app_root()) / "config"
        try:
            prefs = json.loads((config / "maa_option.json").read_text("utf-8-sig"))
            if not isinstance(prefs, dict) or prefs.get("save_draw") is not True:
                return None
            client = json.loads((config / "mxu-MaaPetit.json").read_text("utf-8-sig"))
            if not isinstance(client, dict) or not isinstance(client.get("settings"), dict):
                return None
            return cls(run / "frames") if client["settings"].get("devMode") is True else None
        except (ValueError, OSError):
            return None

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
