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


@dataclass(frozen=True, slots=True)
class SnapshotInventory:
    """Only rows leave the backend. A source identifies a folder, never a verified island."""

    rows: list[dict[str, Any]]
    sources: dict[str, str]

    def source_for(self, stamp: str) -> str:
        if stamp not in self.sources:
            raise ValueError("SnapshotChanged")
        return self.sources[stamp]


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
        for cache, version in self._islands(root, normalize=True):
            if version.stamp == stamp:
                self.require()
                return CacheSnapshot(self, root, cache, version)
        raise ValueError("SnapshotChanged")

    def _islands(
        self, root: Path | str | None, *, normalize: bool, compare: bool = False,
    ) -> Iterator[tuple[GameCacheSet, _Identity]]:
        for cache in self.discover(root):
            if cache.scene != 2 or not cache.nav_path or not cache.btid_paths:
                continue
            self.require()
            try:
                version = _identities(cache, normalize=normalize, compare=compare)
            except OSError:
                # A different account's files may disappear during a switch.
                # Never substitute a remaining candidate for the requested one.
                continue
            except ValueError as exc:
                if str(exc) != "SnapshotChanged":
                    raise
                continue
            yield cache, version

    def candidates(self, root: Path | str | None = None) -> dict[str, GameCacheSet]:
        choices = {v.stamp: cache for cache, v in self._islands(root, normalize=False)}
        if choices:
            self.require()
        return choices

    def inventory(self, selected: str = "", previous_source: str = "") -> SnapshotInventory:
        """Display ordinals distinguish folders without exposing private identifiers."""
        choices = list(self._islands(None, normalize=False, compare=bool(selected)))
        owners = sorted({cache.uid for cache, _ in choices})
        expired = bool(selected) and all(v.stamp != selected for _, v in choices)
        snapshots: list[dict[str, Any]] = []
        sources = {}
        for cache, version in choices:
            if not cache.nav_path:
                continue
            try:
                modified = cache.nav_path.stat().st_mtime_ns // 1_000_000
            except OSError:
                continue
            row = dict(id=version.stamp, account=owners.index(cache.uid)+1, map=cache.map_id,
                       layers=len(cache.btid_paths), time=modified)
            if expired and version.without_open == selected:
                row["addedCostLayer"] = True
            if expired and previous_source == version.source:
                row["sameSource"] = True
            sources[version.stamp] = version.source
            snapshots.append(row)
        if choices:
            self.require()
        return SnapshotInventory(snapshots, sources)

    def discover(self, root: Path | str | None) -> list[GameCacheSet]:
        # Check again at the point of use, including after a long scan.
        return discover_game_cache(root) if self.status() == "allowed" else []


@dataclass(frozen=True, slots=True)
class _Identity:
    stamp: str
    content: str
    source: str
    navigation: str
    layers: str
    without_open: str


def _identities(cache: GameCacheSet, *, normalize: bool = False, compare: bool = False) -> _Identity:
    """Read each file once. Only the reuse key ignores NVDB envelope data.

    The three descriptive versions are independent. None is a substitute
    for the exact owner-scoped snapshot used for selection and publication.
    """
    if not cache.nav_path or not cache.btid_paths:
        raise ValueError("TerrainUnavailable")
    digest = hashlib.sha256(f"terrain-v2\0{cache.uid}\0{cache.scene}\0{cache.map_id}\0".encode())
    source_id = digest.hexdigest()[:24]
    content = digest
    nav, layers = hashlib.sha256(), hashlib.sha256()
    previous = None
    observed = {}
    for name, path in (("nav", cache.nav_path), *sorted(cache.btid_paths.items())):
        info = path.stat()
        observed[path] = (info.st_size, info.st_mtime_ns, info.st_ino)
        # A byte-exact counterfactual, including all layers that sort after
        # OpenArea. Never explain a modified, removed or unknown layer as new.
        if compare and name == "OpenArea":
            previous = digest.copy()
        hashes = [digest]
        if previous is not None and name != "OpenArea":
            hashes.append(previous)
        if content is not digest:
            hashes.append(content)
        if normalize and name != "nav":
            hashes.append(layers)
        header = f"{name}\0{info.st_size}\0".encode()
        for target in hashes:
            target.update(header)
        with path.open("rb") as source:
            if normalize and name == "nav" and info.st_size:
                content = digest.copy()
                with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    digest.update(data)
                    try:
                        with memoryview(data) as view:
                            for payload in terrain_payload(view):
                                with payload:
                                    content.update(payload)
                                    nav.update(payload)
                    except GameCacheFormatError:
                        content = digest
                        nav = hashlib.sha256(data)
            else:
                while block := source.read(256 * 1024):
                    for target in hashes:
                        target.update(block)
    # A later layer can change a file already read. Recheck the set as a
    # whole before reporting either a binding or an explanation.
    for path, before in observed.items():
        after = path.stat()
        if (after.st_size, after.st_mtime_ns, after.st_ino) != before:
            raise ValueError("SnapshotChanged")
    return _Identity(digest.hexdigest()[:24], content.hexdigest()[:24], source_id,
                     nav.hexdigest()[:24], layers.hexdigest()[:24], previous.hexdigest()[:24] if previous else "")


def fingerprint(cache: GameCacheSet) -> str:
    return _identities(cache).stamp


@dataclass(frozen=True)
class CacheSnapshot:
    """One approved source. Recheck discovery, identity and permission before publishing."""

    access: CacheAccess
    root: Path | str | None
    cache: GameCacheSet
    _version: _Identity

    @property
    def stamp(self) -> str:
        return self._version.stamp

    @property
    def content(self) -> str:
        return self._version.content

    def versions(self) -> dict[str, Any]:
        return dict(snapshot=self.stamp, snapshot_version=2, content=self.content,
                    source_version=self._version.source, navigation_version=self._version.navigation,
                    layer_version=self._version.layers)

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
