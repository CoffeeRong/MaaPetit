"""Bounded, relative-time map replay. Coordinates are in tile space, never screen captures."""
from __future__ import annotations

from collections.abc import Callable
import math
from typing import Any


class NavReplay:
    """Keep the original itinerary and subsequent replans, independently of the live GPS trail."""

    def __init__(self, clock_ms: Callable[[], int]) -> None:
        self._clock = clock_ms
        self._started = clock_ms()
        self._events: list[dict[str, Any]] = []
        self._positions: list[tuple[int, float, float]] = []
        self._plans = 0
        self._budget = 8192
        self._truncated = False

    def _elapsed(self) -> int:
        return max(0, int(self._clock() - self._started))

    def position(self, col: float, row: float, *, force: bool = False) -> None:
        if not math.isfinite(col) or not math.isfinite(row):
            return
        t = self._elapsed()
        if self._positions:
            last, x, y = self._positions[-1]
            if not force and (t - last < 120 or math.hypot(x - col, y - row) < 0.15):
                return
        if len(self._positions) >= 8192:
            self._positions = self._positions[::2]
            self._truncated = True
        self._positions.append((t, round(col, 3), round(row, 3)))

    def plan(self, data: dict[str, Any]) -> None:
        origin = data.get("origin")
        if not origin:
            return
        vertices = [origin, *[[s["endCol"], s["endRow"]] for s in data["segments"]]]
        if len(vertices) > self._budget:
            self._truncated = True
        if self._budget >= 2:
            self._events.append({
                "at": self._elapsed(), "kind": "replan" if self._plans else "plan",
                "path": vertices[:self._budget],
            })
            self._budget -= len(vertices)
        self._plans += 1

    def mark(self, kind: str, col: float, row: float) -> None:
        if len(self._events) >= 4096:
            self._truncated = True
            return
        if math.isfinite(col) and math.isfinite(row):
            self._events.append({"at": self._elapsed(), "kind": kind, "point": [round(col, 3), round(row, 3)]})

    def mark_current(self, kind: str) -> None:
        if self._positions:
            _, col, row = self._positions[-1]
            self.mark(kind, col, row)

    def finish(self, failed: bool) -> dict[str, Any]:
        if failed:
            self.mark_current("failure")
        return {
            "elapsedMs": self._elapsed(), "replanCount": max(0, self._plans - 1),
            "positions": self._positions, "events": self._events, "truncated": self._truncated,
        }
