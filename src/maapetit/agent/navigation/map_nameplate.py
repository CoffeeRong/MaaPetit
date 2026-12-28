"""Local identity overrides for island maps, separate from learned calibration."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from maapetit.agent.file_io import write_json
from .island_cache import load_player_name, player_profile_path
from .player_locator import clean_player_name_token


def _token(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("InvalidNameplate")
    raw = value.strip()
    if not raw:
        return ""
    cleaned = clean_player_name_token(raw)
    if len(raw) > 16 or len(cleaned) < 2:
        raise ValueError("InvalidNameplate")
    return cleaned


def _path(root: Path) -> Path:
    return player_profile_path(root).parent / "runtime" / "island-nameplate.json"


def nameplate(root: Path) -> str:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return ""
    # A broken preference must not silently switch identity to a bystander.
    if not isinstance(data, dict):
        raise ValueError("InvalidNameplate")
    return _token(data.get("name"))


def save_nameplate(root: Path, value: object) -> str:
    name = _token(value)
    write_json(_path(root), {"name": name})
    if nameplate(root) != name:
        raise OSError("NameplateChanged")
    return name


def excluded_planet(manual: str, planet: str) -> str:
    # Keep an explicit name even when it is part of the planet name.
    # The pointer and label checks still apply.
    return planet if not manual or clean_player_name_token(manual, planet_name=planet) else ""


def map_identity(root: Path, calibration: dict[str, Any], planet: str) -> tuple[str, str]:
    """Return the target name and the planet label to exclude during OCR."""
    manual = nameplate(root)
    if manual:
        return manual, excluded_planet(manual, planet)
    return str(calibration.get("self_player_name") or load_player_name(root) or ""), planet
