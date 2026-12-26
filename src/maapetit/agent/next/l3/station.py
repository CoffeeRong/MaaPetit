"""One bounded visit with scene verification. Navigation re-anchors after every tool operation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from maapetit.agent.navigation.v2_contracts import wrap_180
from maapetit.agent.next.l2.nav_perception import LoggingTools
from maapetit.agent.next.l3.nav_executors import ReversibleCamera


@dataclass(frozen=True, slots=True)
class StationResult:
    state: str
    reason: str = ""
    swings: int = 0
    picked: bool = False

    def receipt(self) -> dict[str, Any]:
        return {"state": self.state, "reason": self.reason, "swings": self.swings, "picked": self.picked}


class LoggingJob:
    def __init__(self, tools: LoggingTools, camera: ReversibleCamera) -> None:
        self._tools = tools
        self._camera = camera

    def visit(self, *, heading: float, auto_eat: bool) -> StationResult:
        self._tools.prepare(auto_eat)
        receipt = self._camera.turn(wrap_180(heading))
        result = self._chop(auto_eat)
        self._tools.guard()
        self._camera.restore(receipt)
        return result

    def _chop(self, auto_eat: bool) -> StationResult:
        if not self._tools.confirmed():
            return StationResult("skipped", "TreeNotVisible")
        self._tools.face()
        swings = 0
        for _ in range(3):
            if swings:
                self._tools.prepare(auto_eat)
            if not self._tools.confirmed():
                break
            self._tools.swing()
            swings += 1
        if not swings:
            return StationResult("skipped", "TreeNotVisible")
        picked = self._tools.collect()
        if not picked and swings < 3:
            return StationResult("skipped", "TreeLost", swings=swings)
        return StationResult("done", swings=swings, picked=picked)

    def release(self) -> None:
        self._tools.release()
