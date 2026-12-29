"""Local scan inputs. No paths or account identifiers are accepted from the UI."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

import cv2
import numpy as np

from maapetit.agent.diagnostics import save_image
from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.img_types import Frame
from .cache_access import CacheAccess, CacheSnapshot, candidates, fingerprint as fingerprint
from .map_panorama import StitchedPanorama


@dataclass(frozen=True)
class ScanSettings:
    preset: str = "standard"
    horizontal: int = 440
    vertical: int = 215
    settle: int = 280
    snapshot: str = ""
    adaptive: bool = True

    @staticmethod
    def coverage_columns(width: int) -> int:
        # From the NW stop, the standard sweep traverses five 440 px
        # intervals. A sea-only margin can still contain tidal cells.
        return 1 + (5 * 440 + width - 1) // width

    def capture_plan(self, runtime: Any, squeeze: float) -> dict[str, Any]:
        """Use device pixels for diagnostics, natural 720p units for matching.

        Maa scales the input once. Account for horizontal squeeze only when
        generating touch coordinates. Never send native pixels to Runtime.
        """
        try:
            width, height = runtime.controller.resolution
            native = int(width), int(height)
            if min(native) <= 0:
                native = None
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
            native = None
        frame = getattr(getattr(runtime, "viewport", None), "frame_size", None)
        return self.geometry(native, frame, squeeze, getattr(getattr(runtime, "viewport", None), "vertical_scale", 1.))

    def geometry(
        self, native: tuple[int, int] | None, frame: tuple[int, int] | None, squeeze: float, vertical: float,
    ) -> dict[str, Any]:
        size = native or frame
        h, v, delay = self.horizontal, self.vertical, self.settle
        if self.adaptive and size and self.preset != "custom":
            # Small inputs have less texture. Increase overlap. Large inputs
            # take longer to capture, but do not enlarge the control gesture.
            if size[1] <= 720:
                h, v = max(300, round(h * .90)), max(140, round(v * .90))
            if size[0] * size[1] > 1920 * 1080:
                delay += 70
        dx = 2 * max(20, round((h // 2) * squeeze))
        dy = 2 * (round(v * vertical / 2) if self.adaptive and self.preset != "custom" and vertical < 1 else v // 2)
        return dict(preset=self.preset, adaptive=self.adaptive and self.preset != "custom",
                    native=native, capture=frame, squeeze=round(squeeze, 5), settle=delay,
                    step=[round(dx / squeeze), dy], gesture=[dx, dy],
                    native_step=([round(dx * native[0] / 1280), round(dy * native[1] / 720)]
                                 if native else None))

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> ScanSettings:
        if not isinstance(raw, dict):
            raise ValueError("InvalidScan")
        preset = raw.get("preset", "standard")
        snapshot = raw.get("snapshot", "")
        if not isinstance(snapshot, str) or len(snapshot) > 24:
            raise ValueError("InvalidScan")
        adaptive = raw.get("adaptive", True)
        if type(adaptive) is not bool:
            raise ValueError("InvalidScan")
        if preset == "standard":
            return cls(snapshot=snapshot, adaptive=adaptive)
        if preset == "dense":
            return cls("dense", 340, 160, 350, snapshot, adaptive)
        if preset != "custom":
            raise ValueError("InvalidScan")
        def value(key: str, low: int, high: int) -> int:
            v = raw.get(key)
            if type(v) is not int or not low <= v <= high:
                raise ValueError("InvalidScan")
            return v
        return cls(preset, value("horizontal", 300, 460), value("vertical", 140, 220),
                   value("settle", 250, 900), snapshot, adaptive)


class ScanHistory:
    """Four rotating slots for lossless, unregistered maximum-zoom scans."""

    def __init__(self, islands: Path):
        self._access = CacheAccess(islands)
        self._root = islands.parent / "scan-history"
        self._config = islands.parent / "runtime" / "scan-settings.json"

    def settings(self) -> ScanSettings:
        return ScanSettings.parse(read_json(self._config, {}))

    def settings_for_scan(self, root: Path | str | None) -> tuple[ScanSettings, CacheSnapshot | None]:
        """Preserve the distinction between an explicit choice and the only available source."""
        settings = self.settings()
        if self._access.status() != "allowed":
            if settings.snapshot:
                raise ValueError("CacheAccessRequired")
            return settings, None
        try:
            selected = self._access.select(root, settings.snapshot)
        except ValueError as exc:
            if str(exc) == "TerrainUnavailable" and not settings.snapshot:
                return settings, None
            raise
        return settings, selected

    def save(self, settings: ScanSettings) -> None:
        if settings.snapshot:
            if self._access.status() == "allowed":
                if settings.snapshot not in candidates(self._access):
                    raise ValueError("SnapshotChanged")
            elif settings.snapshot != self.settings().snapshot:
                raise ValueError("CacheAccessRequired")
        write_json(self._config, asdict(settings))
        if self.settings() != settings:
            raise ValueError("InvalidScan")

    def _entries(self) -> list[tuple[int, dict[str, Any]]]:
        found = []
        for slot in range(4):
            data = read_json(self._root / f"{slot}.json")
            if isinstance(data, dict) and data.get("id") and isinstance(data.get("time"), int):
                found.append((slot, data))
        return sorted(found, key=lambda pair: pair[1]["time"], reverse=True)

    def tree_reviews(self, island: str) -> list[dict[str, Any]]:
        """Only scans blocked by tree review on this island. No game cache access."""
        return [dict(id=d["id"], time=d["time"], tiles=d.get("tiles", 0))
                for _, d in self._entries()
                if d.get("island") == island and d.get("status") == "TreeReviewRequired"]

    def catalog(self, screen: Any = None) -> dict[str, Any]:
        snapshots = []
        for key, cache in candidates(self._access).items():
            if cache.nav_path:
                snapshots.append(dict(id=key, map=cache.map_id, layers=len(cache.btid_paths),
                                      time=cache.nav_path.stat().st_mtime_ns // 1_000_000))
        scans = [{k: v for k, v in data.items() if k in ("id", "time", "island", "tiles", "overlap", "status", "geometry")}
                 for _, data in self._entries()]
        events = read_json(self._config.with_name("route-history.json"), [])
        try:
            settings = self.settings()
        except ValueError:
            settings = ScanSettings()
        preview = None
        if isinstance(screen, list) and len(screen) == 2 and all(type(v) is int and 0 < v <= 32768 for v in screen):
            ratio = (screen[0] / screen[1]) / (16 / 9)
            preview = settings.geometry((screen[0], screen[1]), None, min(1., 1/ratio), min(1., ratio))
        return dict(settings=asdict(settings), preview=preview, snapshots=snapshots, scans=scans,
                    cacheAccess=self._access.status(),
                    events=events if isinstance(events, list) else [])

    def remember(self, source: StitchedPanorama, center: Frame, island: str, planet: str) -> str:
        meta = source.metadata
        if meta.get("stitch_mode") != "planar_grid":
            return ""
        items = self._entries()
        slot = next((i for i in range(4) if all(s != i for s, _ in items)), items[-1][0] if items else 0)
        key = uuid4().hex
        # Both inputs are HUD-free map crops. Hash them together to reject torn slots.
        digest = hashlib.sha256()
        for name, pixels in (("source", source.image), ("center", center)):
            file = save_image(self._root / f"{slot}-{name}.png", pixels, full_frame=False)
            digest.update(file.read_bytes())
        # Only verified, HUD-free pixels from the same exposure set can travel
        # with the source. Old slots have no strip and keep their original hash.
        coast = source.south is not None
        strip = self._root / f"{slot}-south.png"
        if source.south is not None:
            file = save_image(strip, source.south, full_frame=False)
            digest.update(file.read_bytes())
        else:
            strip.unlink(missing_ok=True)
        quality = meta.get("stitch_quality") or {}
        write_json(self._root / f"{slot}.json", dict(
            id=key, time=time.time_ns() // 1_000_000, island=island, planet=planet, meta=meta,
            geometry=meta.get("capture_plan"), tiles=meta.get("tile_count", 0), south=coast, sha=digest.hexdigest(), status="pending",
            overlap=[quality.get(k + "_overlap") for k in ("horizontal", "vertical")],
        ))
        return key

    def finish(self, key: str, status: str) -> None:
        for slot, data in self._entries():
            if data["id"] == key:
                try:
                    write_json(self._root / f"{slot}.json", {**data, "status": status})
                except OSError:
                    # Scan history cannot roll back a successfully published map.
                    return
                return

    def restore(self, key: str) -> tuple[StitchedPanorama, Frame, str, str]:
        for slot, data in self._entries():
            if data["id"] != key:
                continue
            digest = hashlib.sha256()
            frames = []
            for name in ("source", "center"):
                content = (self._root / f"{slot}-{name}.png").read_bytes()
                digest.update(content)
                frame = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    raise ValueError("InvalidScan")
                frames.append(frame)
            south = None
            if data.get("south") is True:
                raw = (self._root / f"{slot}-south.png").read_bytes()
                digest.update(raw)
                south = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                if south is None or south.shape[1:] != frames[0].shape[1:] or len(south) > 160:
                    raise ValueError("InvalidScan")
            if digest.hexdigest() != data["sha"]:
                raise ValueError("InvalidScan")
            return StitchedPanorama(frames[0], data["meta"], None, south=south), frames[1], data["island"], data["planet"]
        raise ValueError("InvalidScan")
