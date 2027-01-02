"""Private C ABI binding for maapetit-inventory. No paths from a task or account are used to load code."""
from __future__ import annotations

import ctypes
from functools import cache
import json
import os
from pathlib import Path
import sys
from typing import Any
from weakref import finalize


class InventoryError(RuntimeError):
    """The inventory could not be read or updated safely."""


def library_path() -> Path:
    name = {"win32": "maapetit_inventory.dll", "darwin": "libmaapetit_inventory.dylib"}.get(
        sys.platform, "libmaapetit_inventory.so")
    # The host gives the agent its executable path, also for a nonstandard Cargo target dir.
    if host := os.environ.get("MAAPETIT_PUBLISH_HOST"):
        folder = Path(host).resolve().parent
        if sys.platform == "darwin" and folder.name == "MacOS":
            return folder.parent / "Resources" / "runtime" / name
        if folder.name in ("debug", "release") and (folder / "deps" / name).is_file():
            return folder / "deps" / name
        return folder / name
    # A standalone test checkout or an embedded Python runtime.
    for parent in Path(__file__).resolve().parents:
        if (parent / "client/src-tauri/Cargo.toml").is_file():
            target = Path(os.environ.get("CARGO_TARGET_DIR") or parent / "client/src-tauri/target").resolve()
            debug = target / "debug"
            dependency = debug / "deps" / name
            return dependency if dependency.is_file() else debug / name
        if (parent / "interface.json").is_file():
            return parent / name
    return Path(sys.executable).resolve().parent.parent / name


@cache
def _library() -> ctypes.PyDLL:
    # Keep the GIL during short calls. Rust holds no file lock and never calls back into Python.
    try:
        lib = ctypes.PyDLL(str(library_path()))
        lib.maapetit_inventory_now.argtypes = []
        lib.maapetit_inventory_now.restype = ctypes.c_uint64
        lib.maapetit_inventory_new.argtypes = []
        lib.maapetit_inventory_new.restype = ctypes.c_void_p
        lib.maapetit_inventory_call.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.maapetit_inventory_call.restype = ctypes.c_void_p
        for release in (lib.maapetit_inventory_free, lib.maapetit_inventory_drop):
            release.argtypes = [ctypes.c_void_p]
            release.restype = None
        return lib
    except (OSError, AttributeError) as exc:
        raise InventoryError("库存组件无法加载，请检查安装。开发环境请先构建 maapetit-inventory。") from exc


def now_us() -> int:
    """UTC microseconds by the clock of the host, and never the same twice."""
    return int(_library().maapetit_inventory_now())


class Snapshot:
    """Only this wrapper owns the opaque Rust allocation. Never copy a handle."""

    def __init__(self) -> None:
        self._lib = _library()
        self._ptr = self._lib.maapetit_inventory_new()
        if not self._ptr:
            raise InventoryError("无法创建库存快照。")
        finalize(self, self._lib.maapetit_inventory_drop, self._ptr)

    def __reduce__(self) -> Any:
        raise TypeError("inventory snapshots cannot be copied")

    def call(self, op: str, **data: Any) -> Any:
        try:
            payload = json.dumps({op: data} if data else op, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        except (TypeError, ValueError) as exc:
            raise InventoryError("库存记录格式无效。") from exc
        buf = self._lib.maapetit_inventory_call(self._ptr, payload)
        if not buf:
            raise InventoryError("库存记录格式无效或超出上限。")
        try:
            return json.loads(ctypes.string_at(buf))
        finally:
            self._lib.maapetit_inventory_free(buf)
