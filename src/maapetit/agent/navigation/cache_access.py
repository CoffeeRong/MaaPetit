"""Local permission for discovering game terrain files, separate from map imports."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
import hashlib
import os
from pathlib import Path
from typing import Any, Literal

from maapetit.agent.file_io import read_json, write_json
from .game_cache import GameCacheSet, WorldGrid, discover_game_cache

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

    def require(self) -> None:
        if self.status() != "allowed":
            raise ValueError("CacheAccessRequired")

    def select(self, root: Path | str | None, stamp: str = "") -> CacheSnapshot:
        self.require()
        explicit = bool(stamp)
        choices = candidates(self, root)
        if not stamp:
            if not choices:
                raise ValueError("TerrainUnavailable")
            if len(choices) != 1:
                raise ValueError("ChooseSnapshot")
            stamp = next(iter(choices))
        cache = choices.get(stamp)
        if cache is None:
            raise ValueError("SnapshotChanged")
        return CacheSnapshot(self, root, stamp, cache, explicit)

    def discover(self, root: Path | str | None) -> list[GameCacheSet]:
        # Check again at the point of use, including after a long scan.
        return discover_game_cache(root) if self.status() == "allowed" else []


def fingerprint(cache: GameCacheSet) -> str:
    """A typed, length-delimited identity survives copies but not in-place replacement."""
    if not cache.nav_path or not cache.btid_paths:
        raise ValueError("TerrainUnavailable")
    digest = hashlib.sha256(f"terrain-v2\0{cache.uid}\0{cache.scene}\0{cache.map_id}\0".encode())
    for name, path in (("nav", cache.nav_path), *sorted(cache.btid_paths.items())):
        info = path.stat()
        digest.update(f"{name}\0{info.st_size}\0".encode())
        with path.open("rb") as source:
            while block := source.read(256 * 1024):
                digest.update(block)
        after = path.stat()
        if (after.st_size, after.st_mtime_ns, after.st_ino) != (info.st_size, info.st_mtime_ns, info.st_ino):
            raise ValueError("SnapshotChanged")
    return digest.hexdigest()[:24]


def candidates(access: CacheAccess, root: Path | str | None = None) -> dict[str, GameCacheSet]:
    choices = {}
    for cache in access.discover(root):
        if cache.scene == 2 and cache.nav_path and cache.btid_paths:
            access.require()
            choices[fingerprint(cache)] = cache
    if choices:
        access.require()
    return choices


@dataclass(frozen=True)
class CacheSnapshot:
    """One approved source. Recheck discovery, identity and permission before publishing."""

    access: CacheAccess
    root: Path | str | None
    stamp: str
    cache: GameCacheSet
    explicit: bool

    @cached_property
    def _grid(self) -> WorldGrid:
        # Preflight and registration share the geometry of this fingerprint.
        # Permission and the live fingerprint are still checked independently.
        return self.cache.infer_world_grid()

    def bound_grid(
        self, meta: dict[str, Any], *, legacy_choice: bool = False, fresh_scan: bool = False,
    ) -> WorldGrid:
        """Check the recorded owner before replacing metadata, even for congruent coastlines."""
        self.access.require()
        old = meta.get("game_cache")
        source = self.cache
        if old is not None:
            if not isinstance(old, dict) or any(
                str(old.get(field, "")) != str(getattr(source, field)) for field in ("uid", "scene", "map_id")
            ):
                raise ValueError("SnapshotChanged")
            version = old.get("snapshot_version", 1)
            # Legacy file metadata cannot certify a new content fingerprint.
            # Only a user-selected copy or a newly captured view may rebind it.
            if version not in (1, 2) or (not fresh_scan and (
                (version == 2 and old.get("snapshot") != self.stamp) or (version == 1 and not legacy_choice)
            )):
                raise ValueError("SnapshotChanged")
        inferred = self._grid
        if "world_grid" in meta and WorldGrid.from_meta(meta["world_grid"]) != inferred:
            raise ValueError("SnapshotChanged")
        return inferred

    def verify(self) -> None:
        self.access.require()
        try:
            if self.explicit:
                if self.cache not in self.access.discover(self.root) or fingerprint(self.cache) != self.stamp:
                    raise ValueError("SnapshotChanged")
            else:
                choices = candidates(self.access, self.root)
                if choices.get(self.stamp) != self.cache:
                    raise ValueError("SnapshotChanged")
                if len(choices) != 1:
                    raise ValueError("ChooseSnapshot")
        except OSError as exc:
            raise ValueError("SnapshotChanged") from exc
        self.access.require()
