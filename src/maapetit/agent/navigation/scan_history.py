"""Local scan inputs. No paths or account identifiers are accepted from the UI."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

import cv2
import numpy as np

from maapetit.agent.diagnostics import save_image
from maapetit.agent.file_io import process_file_lock, read_json, write_json
from maapetit.agent.game_view import GameViewport, is_exact_16_9
from maapetit.agent.img_types import Frame
from .cache_access import CacheAccess, CacheSnapshot, fingerprint as fingerprint
from .island_cache import IslandCacheStore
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

    def capture_plan(self, viewport: GameViewport | None) -> dict[str, Any]:
        """Use both measurements from the same shot. Gestures always use the 1280×720 grid."""
        return self.geometry(viewport.native_size, viewport.frame_size) if viewport else self.geometry(None, None)

    def geometry(
        self, native: tuple[int, int] | None, frame: tuple[int, int] | None,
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
        dx, dy = 2 * (h // 2), 2 * (v // 2)
        return dict(preset=self.preset, adaptive=self.adaptive and self.preset != "custom",
                    native=native, capture=frame, squeeze=1., settle=delay,
                    step=[dx, dy], gesture=[dx, dy],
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
        self._store = IslandCacheStore(islands)
        self._root = islands.parent / "scan-history"
        self._config = islands.parent / "runtime" / "scan-settings.json"

    def settings(self) -> ScanSettings:
        return ScanSettings.parse(read_json(self._config, {}))

    def require_snapshot(self, expected: str) -> None:
        if not expected:
            raise ValueError("ChooseSnapshot")
        if self.settings().snapshot != expected:
            raise ValueError("SnapshotChanged")

    def preview_settings(self) -> ScanSettings:
        """A damaged preset cannot block a preview or confer a task binding."""
        try:
            return self.settings()
        except ValueError:
            return ScanSettings()

    def settings_for_scan(self, root: Path | str | None) -> tuple[ScanSettings, CacheSnapshot | None]:
        """No chosen snapshot means a standalone photo, even with permission."""
        settings = self.settings()
        if not settings.snapshot:
            return settings, None
        return settings, self._access.select(root, settings.snapshot)

    def _publish_settings(self, settings: ScanSettings, source: str) -> None:
        data = asdict(settings)
        if source:
            data["source_version"] = source
        write_json(self._config, data)
        if self.settings() != settings:
            raise ValueError("InvalidScan")

    def save(self, settings: ScanSettings, *, expected: str | None = None) -> None:
        with process_file_lock(self._config.with_suffix(".lock")):
            # Only a full, explicitly unbound save may repair a corrupt preset.
            current = self.preview_settings() if expected == "" and not settings.snapshot else self.settings()
            if expected is not None and current.snapshot != expected:
                raise ValueError("SnapshotChanged")
            source = ""
            if settings.snapshot:
                if self._access.status() == "allowed":
                    source = self._access.inventory().source_for(settings.snapshot)
                elif settings.snapshot != current.snapshot:
                    raise ValueError("CacheAccessRequired")
            self._publish_settings(settings, source)

    def choose_snapshot(self, stamp: object, expected: object, screen: Any = None) -> dict[str, Any]:
        """Change only the task binding. Previewing terrain never calls this path."""
        if not isinstance(stamp, str) or not isinstance(expected, str) or (stamp and len(stamp) != 24):
            raise ValueError("InvalidScan")
        with process_file_lock(self._config.with_suffix(".lock")):
            settings = self.settings()
            if settings.snapshot != expected:
                raise ValueError("SnapshotChanged")
            # Validate against the exact inventory returned to this dialog. The
            # scan independently re-hashes the selected source before any input.
            inventory = self._access.inventory()
            if stamp:
                self._access.require()
            updated = replace(settings, snapshot=stamp)
            self._publish_settings(updated, inventory.source_for(stamp) if stamp else "")
            return self._view(updated, inventory.rows, screen)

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
        raw = read_json(self._config, {})
        try:
            settings = ScanSettings.parse(raw)
        except ValueError:
            settings = ScanSettings()
        source = raw.get("source_version") if settings.snapshot else ""
        inventory = self._access.inventory(settings.snapshot, source if isinstance(source, str) else "")
        return self._view(settings, inventory.rows, screen)

    def _view(self, settings: ScanSettings, snapshots: list[dict[str, Any]], screen: Any) -> dict[str, Any]:
        scans = [{k: v for k, v in data.items() if k in ("id", "time", "island", "tiles", "overlap", "status", "geometry")}
                 for _, data in self._entries()]
        events = read_json(self._config.with_name("route-history.json"), [])
        preview = unsupported = None
        if isinstance(screen, list) and len(screen) == 2 and all(type(v) is int and 0 < v <= 32768 for v in screen):
            native = (screen[0], screen[1])
            if is_exact_16_9(native):
                preview = settings.geometry(native, None)
            else:
                unsupported = screen
        return dict(settings=asdict(settings), preview=preview, unsupportedScreen=unsupported, snapshots=snapshots, scans=scans,
                    cacheAccess=self._access.status(),
                    events=events if isinstance(events, list) else [])

    def _visual_source(self, island: str) -> Path:
        if (self._store.load_meta(island) or {}).get("map_source") != "visual":
            raise ValueError("InvalidScan")
        return self._store.island_dir(island) / "pano_rect.png"

    def remember(
        self, source: StitchedPanorama, center: Frame, island: str, planet: str, *, visual: bool = False,
    ) -> str:
        meta = source.metadata
        if meta.get("stitch_mode") != "planar_grid":
            return ""
        items = self._entries()
        slot = next((i for i in range(4) if all(s != i for s, _ in items)), items[-1][0] if items else 0)
        key = uuid4().hex
        # Both inputs are HUD-free map crops. Hash them together to reject torn slots.
        digest = hashlib.sha256()
        original = self._root / f"{slot}-source.png"
        if visual:
            # The published photo already contains exactly the captured pixels.
            # Keep a checked reference instead of a second full PNG or a link.
            file = self._visual_source(island)
            meta = {k: v for k, v in meta.items() if k not in ("game_cache", "world_grid")}
        else:
            file = save_image(original, source.image, full_frame=False)
        with file.open("rb") as stream:
            hashlib.file_digest(stream, lambda: digest)
        thumbnail = save_image(self._root / f"{slot}-center.png", center, full_frame=False)
        digest.update(thumbnail.read_bytes())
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
            geometry=meta.get("capture_plan"), tiles=meta.get("tile_count", 0), south=coast, sha=digest.hexdigest(),
            visual=visual, status="visual_ready" if visual else "pending",
            overlap=[quality.get(k + "_overlap") for k in ("horizontal", "vertical")],
        ))
        if visual:
            original.unlink(missing_ok=True)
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
                file = self._root / f"{slot}-{name}.png"
                if name == "source" and data.get("visual") is True:
                    file = self._visual_source(data["island"])
                content = file.read_bytes()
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
            mask = None
            if data.get("visual") is True:
                mask = self._store.photo_visibility(data["island"], self._store.load_meta(data["island"]) or {})
            return StitchedPanorama(frames[0], data["meta"], mask, south=south), frames[1], data["island"], data["planet"]
        raise ValueError("InvalidScan")
