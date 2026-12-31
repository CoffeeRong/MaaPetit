"""岛屿指纹持久化缓存（`cache/islands/<island_id>/`）与树点过滤工具。

全部 JSON 复用 `file_io.read_json` / `write_json` 原子写；PNG 采用同目录临时文件
`fsync` + Win32 退避 `os.replace` 原子写（经 `cv2.imencode`/`imdecode` 兼容中文路径）。
每日进度复用 `daily.clock.server_day_key()`（server 06:00 服务端日重置）。
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Generator, Sequence
from contextlib import ExitStack, contextmanager
import copy
from dataclasses import replace
import datetime as _dt
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any, Literal, Protocol
from uuid import uuid4
from zipfile import BadZipFile

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from maapetit.agent.daily.clock import server_day_key
from maapetit.agent.file_io import read_json, write_json

from .map_objects import MapObjectResult, TreeObject
from .nav_events import save_cache_terrain_preview
from .player_locator import clean_player_name_token
from .scan_identity import incompatible, live_map, same_world, separate_id, switched_mode, terrain_stamp
from .weighted_grid import WeightedTraversableGrid

WoodcutMode = Literal["plain_only", "fruit_only", "all_chop", "shake_then_chop", "shake_only"]
VALID_MODES: frozenset[str] = frozenset({
    "plain_only", "fruit_only", "all_chop", "shake_then_chop", "shake_only",
})

# `deg_per_mouse_px` 的物理合理域：标定/在线学习/跨岛先验共用同一份上下界。
DEG_PER_MOUSE_PX_MIN: float = 0.02
DEG_PER_MOUSE_PX_MAX: float = 0.45

# 三档速度按 0.6 m/格 换算（多组独立测量相互印证）：
#   walk 2.924 m/s / sprint 4.148 m/s / slow 0.857 m/s，全景 0.0375 m/px。
# 旧的 58/68/31 换算回米制只有 2.175/2.55/1.16 m/s —— walk 慢了 34%，慢走高了 35%，
# 而且 sprint/walk 隐式比例 1.172 与实测的 1.4186 差了一个档位。
DEFAULT_CALIBRATION: dict[str, Any] = {
    "v_walk_px_s": 77.97,
    "v_sprint_px_s": 110.61,
    "v_slow_walk_px_s": 22.85,
    "deg_per_mouse_px": 0.046,
    # `dpp_source` 是「这份 dpp 是否在本岛实测过」的唯一权威（`default`/`measured`）。
    # 常量 0.046 与实机实测 0.10129 相差 2.2×，而落库值可能与常量逐位相同，光看数值无法区分
    # 「从未标定」与「标定结果恰好等于常量」，所以必须显式标记；老文件缺该字段时由 `dpp_source_of` 反推。
    "dpp_source": "default",
    "y_speed_scale": 1.0,
    "self_player_name": "",
    "calibrated": False,
    "source": "default",
}


def default_islands_cache_root() -> Path:
    """默认岛屿缓存根目录：`<data_dir>/cache/islands`。"""
    from maapetit.agent.runtime_paths import data_directory
    from maapetit.paths import app_root
    return data_directory(app_root()) / "cache" / "islands"


def player_profile_path(cache_root: Path | str | None = None) -> Path:
    """跨岛全局本机玩家档案路径：`cache/player_profile.json`（与 `islands/` 同级）。"""
    root = Path(cache_root) if cache_root is not None else default_islands_cache_root()
    base = root.parent if root.name == "islands" else root
    return base / "player_profile.json"


def load_player_name(cache_root: Path | str | None = None) -> str:
    """读取跨岛缓存的本机玩家昵称（经通用清洗过滤停用词/噪声，绝不硬编码）。"""
    raw = read_json(player_profile_path(cache_root), default=None)
    if not isinstance(raw, dict):
        return ""
    return clean_player_name_token(str(raw.get("self_player_name") or ""))


def save_player_name(name: str, cache_root: Path | str | None = None) -> str:
    """清洗并原子持久化本机玩家昵称到 `player_profile.json`；无效噪声不覆盖旧值。"""
    cleaned = clean_player_name_token(name)
    if not cleaned:
        return ""
    path = player_profile_path(cache_root)
    existing = read_json(path, default=None)
    payload = dict(existing) if isinstance(existing, dict) else {}
    if payload.get("self_player_name") == cleaned:
        return cleaned
    payload["self_player_name"] = cleaned
    payload["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    write_json(path, payload)
    return cleaned


def default_overrides() -> dict[str, Any]:
    return {
        "revision": 0,
        "excluded_ids": [],
        "forced_ids": [],
        "tree_marks": {},
        "runtime_false_positives": [],
        "miss_counts": {},
        "nav_blocks": [],
        "map_pins": [],
        "include_rects": [],
        "exclude_rects": [],
    }


def default_calibration() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_CALIBRATION)


def dpp_source_of(deg_per_mouse_px: Any, *, explicit: Any = "", calibrated: Any = None) -> str:
    """判定 `deg_per_mouse_px` 的来源：显式标记 > (数值偏离常量且曾标定成功) > `default`。

    反推不出来一律当 `default`（不可信）：宁可多开一次 `M` 图重定位，也不按错误尺度转镜——
    2.2× 的 dpp 误差会让命令 90° 实际转 198°、走 10 格横移 9.5 格。
    """
    src = str(explicit or "").strip().lower()
    if src in {"default", "measured"}:
        return src
    try:
        val = float(deg_per_mouse_px)
    except (TypeError, ValueError):
        return "default"
    base = float(DEFAULT_CALIBRATION["deg_per_mouse_px"])
    if abs(val - base) <= 0.02 * base:
        return "default"
    return "measured" if calibrated else "default"


def machine_dpp_prior(cache_root: Path | str | None = None) -> float | None:
    """本机跨岛 `deg_per_mouse_px` 先验（`cache/player_profile.json`）。

    dpp 是「游戏 + 鼠标灵敏度 + 分辨率」的机器属性而不是岛屿属性：三个实机岛的 `v_walk` 中两个都是
    58 px/s（同一底图缩放）却一个存 0.046 一个存 0.10129，差异来自「从未标定」而非岛屿。
    因此未实测的岛用它起步，远优于写死常量；各岛实测值仍然覆盖它（岛屿间若真有缩放差，会被在线学习纠正）。
    """
    raw = read_json(player_profile_path(cache_root), default=None)
    if not isinstance(raw, dict):
        return None
    try:
        val = float(raw.get("deg_per_mouse_px"))
    except (TypeError, ValueError):
        return None
    return round(val, 5) if DEG_PER_MOUSE_PX_MIN <= val <= DEG_PER_MOUSE_PX_MAX else None


def save_machine_dpp(value: float, cache_root: Path | str | None = None) -> float | None:
    """把已实测 dpp 记入 `player_profile.json`（变化 <1% 不落盘，避免每次在线校准都写文件）。"""
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None
    if not DEG_PER_MOUSE_PX_MIN <= val <= DEG_PER_MOUSE_PX_MAX:
        return None
    path = player_profile_path(cache_root)
    existing = read_json(path, default=None)
    payload = dict(existing) if isinstance(existing, dict) else {}
    try:
        old = float(payload.get("deg_per_mouse_px", 0.0))
    except (TypeError, ValueError):
        old = 0.0
    if old > 0.0 and abs(val - old) <= 0.01 * old:
        return round(old, 5)
    payload["deg_per_mouse_px"] = round(val, 5)
    payload["deg_per_mouse_px_updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    write_json(path, payload)
    return round(val, 5)


def _normalize_overrides(raw: Any) -> dict[str, Any]:
    base = default_overrides()
    if not isinstance(raw, dict):
        return base
    base["revision"] = max(0, int(raw.get("revision", 0) or 0))
    for key in ("excluded_ids", "forced_ids", "runtime_false_positives"):
        vals = raw.get(key, ())
        if isinstance(vals, list):
            base[key] = sorted({str(v) for v in vals if str(v)})
    marks = raw.get("tree_marks")
    if isinstance(marks, dict):
        base["tree_marks"] = {k: value for k, value in marks.items()
                              if isinstance(k, str) and k and value in ("plain", "fruit", "ignore")}
    pins = raw.get("map_pins")
    if isinstance(pins, list):
        base["map_pins"] = [
            {"name": pin["name"][:64], "x": pin["x"], "y": pin["y"]}
            for pin in pins if isinstance(pin, dict) and isinstance(pin.get("name"), str)
            and all(isinstance(pin.get(k), (int, float)) and np.isfinite(pin[k]) for k in ("x", "y"))
        ]
    mc = raw.get("miss_counts", {})
    if isinstance(mc, dict):
        base["miss_counts"] = {str(k): max(0, int(v)) for k, v in mc.items() if str(k)}
    for rkey in ("include_rects", "exclude_rects", "nav_blocks"):
        rects = raw.get(rkey, ())
        if isinstance(rects, list):
            clean: list[list[float]] = []
            for r in rects:
                if isinstance(r, (list, tuple)) and len(r) == 4:
                    rx, ry, rw, rh = (float(v) for v in r)
                    if rw > 0.0 and rh > 0.0:
                        clean.append([round(rx, 2), round(ry, 2), round(rw, 2), round(rh, 2)])
            base[rkey] = clean
    return base


def _write_png_atomic(path: Path, img: Frame) -> Path:
    """编码 PNG 并通过同目录临时文件 + fsync + Win32 退避 replace 原子落盘。"""
    ok, enc = cv2.imencode(".png", img)
    if not ok or enc is None:
        raise ValueError(f"cv2.imencode failed for {path}")
    payload = enc.tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError as err:
                if os.name != "nt" or getattr(err, "winerror", None) not in {5, 32, 33} or attempt == 4:
                    raise
                time.sleep(0.05 * (2 ** attempt))
    finally:
        tmp_path.unlink(missing_ok=True)
    return path


def _read_png(path: Path, flags: int = cv2.IMREAD_COLOR) -> Frame | None:
    if not path.is_file():
        return None
    try:
        buf = np.frombuffer(path.read_bytes(), dtype=np.uint8)
        img = cv2.imdecode(buf, flags)
        return img if (img is not None and img.size > 0) else None
    except (OSError, cv2.error):
        return None


_WIN_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _validate_island_id(island_id: str) -> str:
    cid = str(island_id or "").strip()
    if not cid or cid in {".", ".."} or any(sep in cid for sep in ("/", "\\", ":")):
        raise ValueError(f"invalid island_id: {island_id!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cid):
        raise ValueError(f"invalid island_id: {island_id!r}")
    if cid.split(".", 1)[0].upper() in _WIN_RESERVED_NAMES:
        raise ValueError(f"reserved Windows device name in island_id: {island_id!r}")
    return cid


def map_revision(meta: dict[str, Any]) -> str:
    """兼容未分配版本号的旧地图。更新中的缓存不可规划。"""
    if not meta or meta.get("updating"):
        return ""
    return str(meta.get("map_revision") or meta.get("updated_at") or meta.get("built_at") or "legacy")


@contextmanager
def _map_writer(folder: Path) -> Generator[None]:
    """Same non-blocking OS lock as desktop annotation edits. Closing releases it even on failure."""
    # Review copies leave the source directory byte-for-byte intact.
    locks = folder.parent.parent / "runtime" / "map-writers"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f"{folder.name}.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("MapChanged") from exc
        yield


def _new_workspace(parent: Path, purpose: str) -> Path:
    # A Windows rename keeps the source DACL. tempfile's private 0700
    # would strand the published files under a different desktop token.
    # Inherit the destination's policy without granting any new principals.
    path = parent / f"_map-{purpose}-{uuid4().hex}"
    if os.name == "nt":
        path.mkdir()
    else:
        path.mkdir(mode=0o700)
    return path


@contextmanager
def _staging(parent: Path) -> Generator[IslandCacheStore]:
    work = _new_workspace(parent, "pending")
    try:
        yield IslandCacheStore(work / "islands")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _replace_map(ready: Path, folder: Path, final: dict[str, Any]) -> None:
    """Keep unrelated files in place. The manifest is the commit record, always installed last."""
    manifest = folder / "pano_meta.json"
    backup = _new_workspace(folder, "rollback")
    old = backup / manifest.name
    installed: list[Path] = []
    try:
        if manifest.exists():
            shutil.copyfile(manifest, old)
        write_json(manifest, dict(final, updating=True))
        try:
            for src in sorted(ready.iterdir()):
                if src.name == manifest.name:
                    continue
                dest = folder / src.name
                if dest.exists():
                    dest.replace(backup / src.name)
                installed.append(dest)
                src.replace(dest)
            (ready / manifest.name).replace(manifest)
        except BaseException:
            for dest in reversed(installed):
                original = backup / dest.name
                if original.exists():
                    original.replace(dest)
                else:
                    dest.unlink(missing_ok=True)
            if old.exists():
                old.replace(manifest)
            else:
                manifest.unlink(missing_ok=True)
            raise
    except BaseException:
        # A second I/O failure during rollback must leave the backup and the
        # updating marker intact. No reader can treat a partial map as ready.
        if not any(backup.iterdir()):
            backup.rmdir()
        raise
    shutil.rmtree(backup, ignore_errors=True)


class IslandCacheStore:
    """统一管理 `cache/islands/<island_id>/` 下的全部底图、栅格与 JSON 工件。"""

    def __init__(self, cache_root: Path | str | None = None) -> None:
        self.root = Path(cache_root) if cache_root is not None else default_islands_cache_root()

    def island_dir(self, island_id: str) -> Path:
        return self.root / _validate_island_id(island_id)

    def update_scan_preview(self, image: Frame | None) -> None:
        """独立保留最近一次未配准的扫描，不为它创建岛屿、版本、标记或可寻路栅格。"""
        path = self.root / "unregistered-preview.png"
        if image is None:
            path.unlink(missing_ok=True)
        else:
            _write_png_atomic(path, image)

    def list_island_ids(self) -> list[str]:
        """Leave incomplete records visible for diagnostics, exclude review-only photos."""
        if not self.root.is_dir():
            return []
        return sorted(
            p.name for p in self.root.iterdir()
            if p.is_dir() and (p / "pano_meta.json").is_file()
            and (meta := self.load_meta(p.name)) is not None
            and not meta.get("tree_review_of") and (not meta or live_map(meta))
        )

    def resolve_import_id(
        self, candidate: str, source: dict[str, Any],
    ) -> str:
        """同名、相似图像也可能来自另一存档。已有缓存身份冲突时分开保存。"""
        seed = candidate
        attempt = 0
        while self.island_dir(candidate).exists():
            before = self.load_meta(candidate)
            origin = before and before.get("tree_review_of")
            if (before and live_map(before) and isinstance(origin, str) and candidate == seed and terrain_stamp(source)
                    and source.get("stitch_mode") in ("planar_grid", "flat_wasd_rows")
                    and self.mode_copy_id(origin, source) == candidate):
                return candidate
            if before and live_map(before) and not origin and not incompatible(before, source):
                if (switched_mode(before, source) and terrain_stamp(before)
                        and same_world(before, source)):
                    target = self.mode_copy_id(candidate, source)
                    if self.island_dir(target).exists():
                        return target
                break
            candidate = separate_id(seed, source, attempt=attempt)
            attempt += 1
        return candidate

    def mode_copy_id(self, origin: str, source: dict[str, Any]) -> str:
        """Only a verified sibling may receive another scan of its own mode."""
        attempt = 0
        while True:
            target = separate_id(origin, source, mode_copy=True, attempt=attempt)
            if not self.island_dir(target).exists():
                return target
            copy = self.load_meta(target) or {}
            if (live_map(copy) and copy.get("tree_review_of") == origin and copy.get("stitch_mode") == source.get("stitch_mode")
                    and terrain_stamp(copy) == terrain_stamp(source) and same_world(copy, source)):
                return target
            attempt += 1

    def revisions(self, island_id: str) -> tuple[str, int]:
        meta = self.load_meta(island_id) or {}
        if meta.get("updating"):
            raise ValueError("MapChanged")
        return map_revision(meta), int(self.load_overrides(island_id)["revision"])

    def publish_map(
        self, island_id: str, pano: Frame, center: Frame, meta: dict[str, Any],
        grid: WeightedTraversableGrid, objects: MapObjectResult, overrides: dict[str, Any],
        calibration: dict[str, Any] | None, *, expected: tuple[str, int] | None = None,
        verify: Callable[[], None] | None = None,
    ) -> None:
        """Encode first. Only a complete, current generation may supersede a working map."""
        folder = self.island_dir(island_id)
        prior = expected if expected is not None else self.revisions(island_id)
        self.root.mkdir(parents=True, exist_ok=True)
        height, width = pano.shape[:2]
        final = dict(meta, island_id=island_id, map_revision=uuid4().hex, pano_w=width, pano_h=height,
                     tile_px=grid.resolution_px, has_terrain=grid.terrain is not None)
        final.pop("updating", None)
        with _staging(folder if folder.is_dir() else self.root) as pending:
            pending.save_pano(island_id, pano, transparent_edges=bool(final.get("scan_alignment")))
            pending.save_center_thumb(island_id, center)
            final["grid_sha256"] = pending._stage_grid(island_id, grid)
            pending.save_objects(island_id, objects)
            pending.save_overrides(island_id, overrides)
            if calibration is not None:
                pending.save_calibration(island_id, calibration)
            ready = pending.island_dir(island_id)
            if save_cache_terrain_preview(ready, grid) is None:
                raise OSError("生成岛屿地形预览失败，请重新更新地图")
            pending.save_meta(island_id, final)
            if not folder.exists() and prior == ("", 0):
                if verify:
                    verify()
                ready.rename(folder)
            else:
                with _map_writer(folder):
                    if verify:
                        verify()
                    if self.revisions(island_id) != prior:
                        raise ValueError("MapChanged")
                    _replace_map(ready, folder, final)
        meta.clear()
        meta.update(final)
        try:
            self.update_scan_preview(None)
        except OSError:
            pass

    @contextmanager
    def stage_new(self, target: str) -> Generator[IslandCacheStore]:
        """Publish an independent map in one rename, without clearing the scan preview."""
        destination = self.island_dir(target)
        self.root.mkdir(parents=True, exist_ok=True)
        with _staging(self.root) as staging:
            folder = staging.island_dir(target)
            folder.mkdir(parents=True)
            yield staging
            if destination.exists():
                raise ValueError("MapChanged")
            folder.rename(destination)

    @contextmanager
    def stage_copy(
        self, origin: str, target: str, revision: str, edits: int,
    ) -> Generator[IslandCacheStore]:
        """Expose a complete copy only if the source and its marks are still current."""
        # Do not lock during detection or encoding. Hold the origin lock
        # across the final revision check and stage_new's atomic rename.
        with ExitStack() as commit, self.stage_new(target) as staging:
            yield staging
            if self.revisions(origin) != (revision, edits):
                raise ValueError("MapChanged")
            # Recheck after acquiring the writer lock. Only this second read
            # and the subsequent rename form the publication transaction.
            commit.enter_context(_map_writer(self.island_dir(origin)))
            if self.revisions(origin) != (revision, edits):
                raise ValueError("MapChanged")

    def save_terrain_map(self, target: str, grid: WeightedTraversableGrid, meta: dict[str, Any]) -> None:
        """A terrain preview has no camera image, thumbnail or recognized trees."""
        if grid.terrain is None or not np.isfinite(grid.cost).any():
            raise ValueError("TerrainUnavailable")
        digest = self._stage_grid(target, grid)
        self.save_objects(target, MapObjectResult(detector="game_cache"))
        self.save_overrides(target, default_overrides())
        meters = float(grid.terrain.cell_meters)
        self.save_calibration(target, dict(default_calibration(), cell_meters=meters,
                                           meters_per_pixel=meters / grid.resolution_px))
        if save_cache_terrain_preview(self.island_dir(target), grid) is None:
            raise OSError("TerrainUnavailable")
        self.save_meta(target, dict(
            meta, island_id=target, map_source="game_cache", map_revision=uuid4().hex, grid_sha256=digest,
            pano_w=grid.pano_w, pano_h=grid.pano_h, tile_px=grid.resolution_px,
            has_terrain=True, updated_at=_dt.datetime.now().isoformat(timespec="seconds"),
        ))

    def publish_visual(
        self, target: str, photo: Frame, center: Frame, objects: MapObjectResult, metadata: dict[str, Any],
        *, visibility: Frame | None = None,
    ) -> dict[str, Any]:
        """One immutable photographic canvas. No coordinate or terrain sidecars."""
        h, w = photo.shape[:2]
        meta = dict(metadata, island_id=target, map_source="visual", map_revision=uuid4().hex,
                    has_terrain=False, pano_w=w, pano_h=h, built_at=_dt.datetime.now().isoformat(timespec="seconds"))
        with self.stage_new(target) as staging:
            staging.save_pano(target, photo)
            if visibility is not None:
                _write_png_atomic(staging.island_dir(target) / "photo_valid.png", visibility)
                meta["visibility_sha256"] = hashlib.sha256(visibility).hexdigest()
            staging.save_center_thumb(target, center)
            staging.save_objects(target, objects)
            staging.save_overrides(target, default_overrides())
            staging.save_meta(target, meta)
        return meta

    def photo_visibility(self, island: str, meta: dict[str, Any]) -> Frame | None:
        if "visibility_sha256" not in meta:
            return None
        path = self.island_dir(island) / "photo_valid.png"
        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("InvalidScan")
        mask = _read_png(path, cv2.IMREAD_GRAYSCALE)
        if (mask is None or mask.shape != (meta["pano_h"], meta["pano_w"])
                or hashlib.sha256(mask).hexdigest() != meta["visibility_sha256"]):
            raise ValueError("InvalidScan")
        return mask

    def publish_tree_copy(
        self, origin: str, meta: dict[str, Any], grid: WeightedTraversableGrid | None,
        objects: MapObjectResult, overrides: dict[str, Any],
    ) -> str:
        """Publish only the derived copy. Preserve the original centre thumbnail and any failed scan."""
        source = self.island_dir(origin)
        target = f"{meta.get('planet_name') or 'island'}_{uuid4().hex[:12]}"
        with self.stage_copy(origin, target, map_revision(meta), overrides["revision"]) as staging:
            folder = staging.island_dir(target)
            for name in ("pano_rect.png", "center_thumb.png", "pano_preview.png", "pano_preview.jpg", "calibration.json", "photo_valid.png"):
                path = source / name
                if name == "pano_rect.png" or (name == "photo_valid.png" and "visibility_sha256" in meta) or path.is_file():
                    if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
                        raise ValueError("InvalidScan")
                    shutil.copyfile(path, folder / name)
            staging.save_objects(target, objects)
            staging.save_overrides(target, overrides)
            if grid is not None:
                meta = dict(meta, grid_sha256=staging._stage_grid(target, grid))
                if save_cache_terrain_preview(folder, grid) is None:
                    raise OSError("TerrainUnavailable")
            elif meta.get("map_source") != "visual":
                raise ValueError("InvalidScan")
            staging.save_meta(target, dict(meta, island_id=target, map_revision=uuid4().hex,
                                           updated_at=_dt.datetime.now().isoformat(timespec="seconds")))
        return target

    def save_pano(self, island_id: str, pano_rect_bgr: Frame, *, transparent_edges: bool = False) -> Path:
        # Keep unseen world-grid margins transparent in the atlas without
        # shifting its origin. Localization still decodes the original BGR.
        image = pano_rect_bgr
        if transparent_edges:
            image = cv2.cvtColor(pano_rect_bgr, cv2.COLOR_BGR2BGRA)
            image[:, :, 3] = np.where(pano_rect_bgr.max(axis=2) > 6, 255, 0)
        out_path = _write_png_atomic(self.island_dir(island_id) / "pano_rect.png", image)
        # 超大底图（如 6144×6144）同步写出 2048px 级轻量化预览图，供悬浮小地图秒开且避免触发体积上限。
        preview_path = out_path.with_name("pano_preview.jpg")
        alpha_preview = preview_path.with_suffix(".png")
        ph, pw = image.shape[:2]
        if not transparent_edges or max(ph, pw) <= 2048:
            alpha_preview.unlink(missing_ok=True)
        if max(ph, pw) > 2048:
            scale = 2048.0 / float(max(ph, pw))
            prev = cv2.resize(
                image,
                (max(1, int(round(pw * scale))), max(1, int(round(ph * scale)))),
                interpolation=cv2.INTER_AREA,
            )
            if transparent_edges:
                _write_png_atomic(alpha_preview, prev)
                preview_path.unlink(missing_ok=True)
                return out_path
            ok_jpg, buf_jpg = cv2.imencode(".jpg", prev, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            if ok_jpg:
                tmp_jpg = preview_path.with_suffix(".jpg.tmp")
                tmp_jpg.write_bytes(buf_jpg.tobytes())
                tmp_jpg.replace(preview_path)
        elif preview_path.exists():
            preview_path.unlink(missing_ok=True)
        return out_path

    def load_pano(self, island_id: str) -> Frame | None:
        return _read_png(self.island_dir(island_id) / "pano_rect.png", cv2.IMREAD_COLOR)

    def save_center_thumb(self, island_id: str, center_bgr: Frame) -> Path:
        gray = cv2.cvtColor(center_bgr, cv2.COLOR_BGR2GRAY) if center_bgr.ndim == 3 else center_bgr
        h, w = gray.shape[:2]
        cw, ch = max(8, int(round(w * 0.72))), max(8, int(round(h * 0.72)))
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        crop = gray[y0 : y0 + ch, x0 : x0 + cw]
        thumb = cv2.resize(crop, (160, 96), interpolation=cv2.INTER_AREA)
        return _write_png_atomic(self.island_dir(island_id) / "center_thumb.png", thumb)

    def save_diagnostic(self, island_id: str, diag_bgr: Frame) -> Path:
        return _write_png_atomic(self.island_dir(island_id) / "diagnostic_map.png", diag_bgr)

    def save_meta(self, island_id: str, meta: dict[str, Any]) -> Path:
        path = self.island_dir(island_id) / "pano_meta.json"
        write_json(path, dict(meta))
        return path

    def load_meta(self, island_id: str) -> dict[str, Any] | None:
        data = read_json(self.island_dir(island_id) / "pano_meta.json", default=None)
        return data if isinstance(data, dict) else None

    def save_grid(self, island_id: str, grid: WeightedTraversableGrid) -> Path:
        return grid.save(self.island_dir(island_id) / "grid.npz")

    def _stage_grid(self, island_id: str, grid: WeightedTraversableGrid) -> str:
        with self.save_grid(island_id, grid).open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def motion_grid(self, island_id: str) -> WeightedTraversableGrid | None:
        """Legacy motion tasks lack the navigation session's live-map guard."""
        meta = self.load_meta(island_id) or {}
        if not live_map(meta):
            return None
        grid = self.load_grid(island_id)
        if self.revisions(island_id)[0] != map_revision(meta):
            return None
        return grid

    def load_grid(self, island_id: str) -> WeightedTraversableGrid | None:
        # Validate and decode the same file descriptor. Older manifests have no digest.
        meta = self.load_meta(island_id) or {}
        if meta.get("updating") or meta.get("map_source") == "visual":
            return None
        try:
            with (self.island_dir(island_id) / "grid.npz").open("rb") as stream:
                if "grid_sha256" in meta:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != meta["grid_sha256"]:
                        return None
                    stream.seek(0)
                return WeightedTraversableGrid.load(stream)
        except (OSError, ValueError, KeyError, BadZipFile):
            return None

    def save_objects(self, island_id: str, result: MapObjectResult) -> Path:
        path = self.island_dir(island_id) / "objects.json"
        write_json(path, result.to_dict())
        return path

    def load_objects(self, island_id: str) -> MapObjectResult | None:
        data = read_json(self.island_dir(island_id) / "objects.json", default=None)
        if not isinstance(data, dict):
            return None
        try:
            return MapObjectResult.from_dict(data)
        except (KeyError, TypeError, ValueError):
            return None

    def load_overrides(self, island_id: str) -> dict[str, Any]:
        raw = read_json(self.island_dir(island_id) / "user_overrides.json", default=None)
        return _normalize_overrides(raw)

    def save_overrides(self, island_id: str, overrides: dict[str, Any]) -> Path:
        path = self.island_dir(island_id) / "user_overrides.json"
        write_json(path, _normalize_overrides(overrides))
        return path

    def load_calibration(self, island_id: str) -> dict[str, Any]:
        base = default_calibration()
        raw = read_json(self.island_dir(island_id) / "calibration.json", default=None)
        if isinstance(raw, dict):
            base.update(raw)
        # 老文件没有 `dpp_source` 时按「数值 + calibrated」反推，见 `dpp_source_of`；结果写回字典供
        # `PoseConfig`/日志使用（内存里带标记，绝不改盘上的旧文件）。
        base["dpp_source"] = dpp_source_of(
            base.get("deg_per_mouse_px"), explicit=raw.get("dpp_source") if isinstance(raw, dict) else "",
            calibrated=base.get("calibrated"),
        )
        if base["dpp_source"] == "default":
            # 未实测的岛不阻断运行（老用户已有 0.046 落库，直接拒绝会让所有人无法砍树），只做两件事：
            # 1) 用本机跨岛先验替换常量值，消掉最常见的 2.2× 系统性缩放误差；
            # 2) 打 `dpp_needs_calibration` 提示，交给上层日志/界面提醒做一次正式标定。
            base["dpp_needs_calibration"] = True
            prior = machine_dpp_prior(self.root)
            if prior is not None:
                base["dpp_file_value"] = base.get("deg_per_mouse_px")
                base["deg_per_mouse_px"] = prior
                base["dpp_prior_from"] = "player_profile"
        else:
            base.pop("dpp_needs_calibration", None)
        return base

    def save_calibration(self, island_id: str, calibration: dict[str, Any]) -> Path:
        merged = default_calibration()
        merged.update(calibration)
        explicit = str((calibration or {}).get("dpp_source") or "").strip().lower()
        merged["dpp_source"] = dpp_source_of(
            merged.get("deg_per_mouse_px"), explicit=explicit, calibrated=merged.get("calibrated"),
        )
        for key in ("dpp_needs_calibration", "dpp_prior_from", "dpp_file_value"):
            merged.pop(key, None)
        path = self.island_dir(island_id) / "calibration.json"
        write_json(path, merged)
        # 只有「实测」值才升级跨岛先验：默认回退 / 未标定岛里的历史值（如某岛残留 0.18 但
        # calibrated=false）绝不能污染其它岛。
        if merged["dpp_source"] == "measured" and (explicit == "measured" or merged.get("calibrated")):
            save_machine_dpp(float(merged["deg_per_mouse_px"]), self.root)
        return path

    def load_daily_progress(
        self,
        island_id: str,
        *,
        now: _dt.datetime | None = None,
    ) -> dict[str, Any]:
        """读取当日砍树/摇果进度；跨过 server 06:00 自动归零返回新日键结构。"""
        today = server_day_key(now)
        raw = read_json(self.island_dir(island_id) / "daily_progress.json", default=None)
        if not isinstance(raw, dict) or str(raw.get("day_key", "")) != today:
            return {"day_key": today, "done_ids": [], "shaken_ids": []}
        done = sorted({str(v) for v in (raw.get("done_ids") or ()) if str(v)})
        shaken = sorted({str(v) for v in (raw.get("shaken_ids") or ()) if str(v)})
        return {"day_key": today, "done_ids": done, "shaken_ids": shaken}

    def save_daily_progress(
        self,
        island_id: str,
        progress: dict[str, Any],
        *,
        now: _dt.datetime | None = None,
    ) -> Path:
        day_key = str(progress.get("day_key") or server_day_key(now))
        payload = {
            "day_key": day_key,
            "done_ids": sorted({str(v) for v in (progress.get("done_ids") or ()) if str(v)}),
            "shaken_ids": sorted({str(v) for v in (progress.get("shaken_ids") or ()) if str(v)}),
        }
        path = self.island_dir(island_id) / "daily_progress.json"
        write_json(path, payload)
        return path


def shift_overrides_rects(
    overrides: dict[str, Any],
    shift_xy: tuple[float, float],
) -> dict[str, Any]:
    """当底图重建/更新发生刚体平移时，同步平移 `include_rects` 与 `exclude_rects`。"""
    norm = _normalize_overrides(overrides)
    sx, sy = float(shift_xy[0]), float(shift_xy[1])
    if abs(sx) < 1e-4 and abs(sy) < 1e-4:
        return norm
    changed = False
    for rkey in ("include_rects", "exclude_rects", "nav_blocks"):
        if norm[rkey]:
            norm[rkey] = [
                [round(r[0] + sx, 2), round(r[1] + sy, 2), r[2], r[3]]
                for r in norm[rkey]
            ]
            changed = True
    for pin in norm["map_pins"]:
        pin["x"] = round(pin["x"] + sx, 2)
        pin["y"] = round(pin["y"] + sy, 2)
        changed = True
    if changed:
        norm["revision"] += 1
    return norm


def record_runtime_miss(
    overrides: dict[str, Any],
    tree_id: str,
    *,
    confirm_threshold: int = 2,
) -> tuple[dict[str, Any], bool]:
    """记录一次运行时近身未见树；连续达到 `confirm_threshold` 次后自动拉入误标黑名单。"""
    tid = str(tree_id or "").strip()
    if not tid:
        raise ValueError("tree_id must be non-empty")
    thr = max(1, int(confirm_threshold))
    updated = _normalize_overrides(overrides)
    count = int(updated["miss_counts"].get(tid, 0)) + 1
    updated["miss_counts"][tid] = count
    confirmed = count >= thr
    if confirmed and tid not in updated["runtime_false_positives"]:
        updated["runtime_false_positives"] = sorted([*updated["runtime_false_positives"], tid])
    updated["revision"] += 1
    return (updated, confirmed)


def _point_in_any_rect(x: float, y: float, rects: Sequence[Sequence[float]]) -> bool:
    for r in rects:
        if len(r) != 4:
            continue
        rx, ry, rw, rh = float(r[0]), float(r[1]), float(r[2]), float(r[3])
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return True
    return False


_TREE_MODE_PREDICATES: dict[str, Callable[[TreeObject], bool]] = {
    "plain_only": lambda t: t.species == "plain",
    "fruit_only": lambda t: t.species == "fruit",
    "shake_only": lambda t: t.species == "fruit",
    "all_chop": lambda _t: True,
    "shake_then_chop": lambda _t: True,
}


class _CachedObject(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def x(self) -> float: ...

    @property
    def y(self) -> float: ...


def filter_cached_objects[T: _CachedObject](
    objects: Sequence[T],
    *,
    predicate: Callable[[T], bool] | None = None,
    overrides: dict[str, Any] | None = None,
    done_ids: Collection[str] = (),
) -> list[T]:
    """通用声明式地图目标过滤器：供任意寻路任务按自定义谓词、框选/黑名单覆写与已完成集合筛选目标。"""
    ov = _normalize_overrides(overrides)
    done = set(done_ids)
    forced = set(ov["forced_ids"])
    blocked = set(ov["excluded_ids"]) | set(ov["runtime_false_positives"])
    inc_rects = ov["include_rects"]
    exc_rects = ov["exclude_rects"]

    out: list[T] = []
    for obj in objects:
        if getattr(obj, "removed", False) or obj.id in done:
            continue
        if obj.id not in forced:
            if obj.id in blocked:
                continue
            if _point_in_any_rect(obj.x, obj.y, exc_rects):
                continue
            if inc_rects and not _point_in_any_rect(obj.x, obj.y, inc_rects):
                continue
        if callable(predicate) and not predicate(obj):
            continue
        out.append(obj)
    return out


def reviewed_trees(trees: Sequence[TreeObject], overrides: dict[str, Any] | None) -> list[TreeObject]:
    """Apply corrections without losing the original detection or overriding task exclusions."""
    marks = (overrides or {}).get("tree_marks") or {}
    result = []
    for tree in trees:
        label = marks.get(tree.id)
        if tree.removed or label == "ignore":
            continue
        if label in ("plain", "fruit") and tree.species != label:
            tree = replace(tree, species=label, has_fruit_now=False)
        result.append(tree)
    return result


def filter_target_trees(
    trees: Sequence[TreeObject],
    *,
    mode: WoodcutMode | str = "all_chop",
    overrides: dict[str, Any] | None = None,
    daily_done_ids: Collection[str] = (),
) -> list[TreeObject]:
    """按声明式模式表 `_TREE_MODE_PREDICATES` 与用户覆写过滤目标树。"""
    predicate = _TREE_MODE_PREDICATES.get(str(mode))
    if predicate is None:
        raise ValueError(f"unsupported woodcutting mode: {mode!r}")
    return filter_cached_objects(reviewed_trees(trees, overrides), predicate=predicate,
                                 overrides=overrides, done_ids=daily_done_ids)

__all__ = [
    "DEFAULT_CALIBRATION",
    "DEG_PER_MOUSE_PX_MAX",
    "DEG_PER_MOUSE_PX_MIN",
    "IslandCacheStore",
    "VALID_MODES",
    "WoodcutMode",
    "default_calibration",
    "dpp_source_of",
    "machine_dpp_prior",
    "save_machine_dpp",
    "default_islands_cache_root",
    "default_overrides",
    "filter_cached_objects",
    "filter_target_trees",
    "reviewed_trees",
    "load_player_name",
    "player_profile_path",
    "record_runtime_miss",
    "save_player_name",
    "shift_overrides_rects",
]
