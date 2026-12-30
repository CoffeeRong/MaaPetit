"""Local permission for discovering game terrain files, separate from map imports."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
import hashlib
import mmap
import os
from pathlib import Path
from typing import Any, Literal

from maapetit.agent.file_io import read_json, write_json
from .game_cache import GameCacheFormatError, GameCacheSet, WorldGrid, discover_game_cache, terrain_payload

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
        if not stamp:
            raise ValueError("ChooseSnapshot")
        for cache, revision, content in self._islands(root, normalize=True):
            if revision == stamp:
                self.require()
                return CacheSnapshot(self, root, stamp, cache, content)
        raise ValueError("SnapshotChanged")

    def _islands(
        self, root: Path | str | None, *, normalize: bool,
    ) -> Iterator[tuple[GameCacheSet, str, str]]:
        for cache in self.discover(root):
            if cache.scene != 2 or not cache.nav_path or not cache.btid_paths:
                continue
            self.require()
            try:
                revision, content = _identities(cache, normalize=normalize)
            except OSError:
                # A different account's files may disappear during a switch.
                # Never substitute a remaining candidate for the requested one.
                continue
            except ValueError as exc:
                if str(exc) != "SnapshotChanged":
                    raise
                continue
            yield cache, revision, content

    def candidates(self, root: Path | str | None = None) -> dict[str, GameCacheSet]:
        choices = {stamp: cache for cache, stamp, _ in self._islands(root, normalize=False)}
        if choices:
            self.require()
        return choices

    def discover(self, root: Path | str | None) -> list[GameCacheSet]:
        # Check again at the point of use, including after a long scan.
        return discover_game_cache(root) if self.status() == "allowed" else []


def _identities(cache: GameCacheSet, *, normalize: bool = False) -> tuple[str, str]:
    """Hash every file byte for consent. Only the reuse key ignores NVDB envelopes."""
    if not cache.nav_path or not cache.btid_paths:
        raise ValueError("TerrainUnavailable")
    digest = hashlib.sha256(f"terrain-v2\0{cache.uid}\0{cache.scene}\0{cache.map_id}\0".encode())
    content = digest
    for name, path in (("nav", cache.nav_path), *sorted(cache.btid_paths.items())):
        info = path.stat()
        header = f"{name}\0{info.st_size}\0".encode()
        digest.update(header)
        if content is not digest:
            content.update(header)
        with path.open("rb") as source:
            if normalize and name == "nav" and info.st_size:
                # Map the file only during selection. Do not retain a copy,
                # allocate a raster or decode polygons for a preview hit.
                content = digest.copy()
                with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    digest.update(data)
                    try:
                        with memoryview(data) as view:
                            for payload in terrain_payload(view):
                                with payload:
                                    content.update(payload)
                    except GameCacheFormatError:
                        # Unrecognised containers cannot share a normalized key.
                        content = digest
            else:
                while block := source.read(256 * 1024):
                    digest.update(block)
                    if content is not digest:
                        content.update(block)
        after = path.stat()
        if (after.st_size, after.st_mtime_ns, after.st_ino) != (info.st_size, info.st_mtime_ns, info.st_ino):
            raise ValueError("SnapshotChanged")
    return digest.hexdigest()[:24], content.hexdigest()[:24]


def fingerprint(cache: GameCacheSet) -> str:
    return _identities(cache)[0]


@dataclass(frozen=True)
class CacheSnapshot:
    """One approved source. Recheck discovery, identity and permission before publishing."""

    access: CacheAccess
    root: Path | str | None
    stamp: str
    cache: GameCacheSet
    content: str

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
            if type(version) is not int or version not in (1, 2) or (not fresh_scan and (
                (version == 2 and old.get("snapshot") != self.stamp and old.get("content") != self.content) or (version == 1 and not legacy_choice)
            )):
                raise ValueError("SnapshotChanged")
        inferred = self._grid
        if "world_grid" in meta and WorldGrid.from_meta(meta["world_grid"]) != inferred:
            raise ValueError("SnapshotChanged")
        return inferred

    def verify(self) -> None:
        self.access.require()
        try:
            if self.cache not in self.access.discover(self.root) or fingerprint(self.cache) != self.stamp:
                raise ValueError("SnapshotChanged")
        except OSError as exc:
            raise ValueError("SnapshotChanged") from exc
        self.access.require()
