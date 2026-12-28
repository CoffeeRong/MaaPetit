"""Local permission for discovering game terrain files, separate from map imports."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Literal

from maapetit.agent.file_io import read_json, write_json
from .game_cache import GameCacheSet, discover_game_cache

Decision = Literal["ask", "allowed", "denied"]


class CacheAccess:
    """A copied island, task override or scan preset cannot confer read access."""

    def __init__(self, islands: Path):
        base = islands.parent if islands.name == "islands" else islands
        self._path = base / "runtime" / "island-cache-access.json"
        # Re-prompt if a portable data directory moves or changes user.
        scope = [os.path.normcase(str(path.resolve())) for path in (Path.home(), islands)]
        self._scope = hashlib.sha256("\0".join(scope).encode()).hexdigest()

    def status(self) -> Decision:
        data = read_json(self._path)
        if isinstance(data, dict) and data.get("scope") == self._scope:
            if data.get("decision") == "allowed":
                return "allowed"
            if data.get("decision") == "denied":
                return "denied"
        return "ask"

    def decide(self, decision: object) -> None:
        if decision not in ("allowed", "denied"):
            raise ValueError("InvalidCacheAccess")
        write_json(self._path, {"scope": self._scope, "decision": decision})
        if self.status() != decision:
            raise ValueError("CacheAccessChanged")

    def discover(self, root: Path | str | None) -> list[GameCacheSet]:
        # Check again at the point of use, including after a long scan.
        return discover_game_cache(root) if self.status() == "allowed" else []
