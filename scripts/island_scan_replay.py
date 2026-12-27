"""Recheck maximum-zoom island scans against local, hash-pinned footage and terrain.

Run with uv run --frozen python scripts/island_scan_replay.py ROOT CATALOG [CASE ...].
ROOT contains the captured files. The JSON catalog points to files relative to
ROOT, so debug frames, account names and personal maps can stay off Git.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from maapetit.agent.navigation._panorama_planar import stitch_zoom_grid
from maapetit.agent.navigation._panorama_south import SouthEdge
from maapetit.agent.navigation._panorama_sweep import cropped_border_ratios
from maapetit.agent.navigation._panorama_water import SeaModel
from maapetit.agent.navigation._scan_cleanup import clean_scan_player
from maapetit.agent.navigation.island_cache import default_overrides
from maapetit.agent.navigation.map_objects import MapObjectResult
from maapetit.agent.navigation.map_zoom import at_zoom, zoom_fraction
from maapetit.agent.navigation.scan_registration import register_scan


def _read(root: Path, record: dict[str, str]) -> bytes:
    path = (root / record["file"]).resolve()
    if not path.is_relative_to(root) or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Invalid scan input")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"Input changed: {path.name}")
    return data


def replay(root: Path, case: dict[str, Any]) -> dict[str, Any]:
    """Use the same sweep geometry, south edge, registration and crop guards as the scanner."""
    root = root.resolve()
    x, y, width, height = case["viewport"]
    edge = SouthEdge((x, y, width, height), 1.)

    def picture(entry: dict[str, str]):
        frame = cv2.imdecode(np.frombuffer(_read(root, entry), np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("Cannot decode scan input")
        return frame

    cells, tiles, zooms = [], [], []
    for index, source in enumerate(case["tiles"]):
        row, column = source["cell"]
        cells.append((row, column))
        frame = picture(source["frame"])
        fraction = zoom_fraction(frame)
        if not at_zoom(fraction, "max"):
            raise ValueError(f"Missing maximum zoom at frame {index}")
        zooms.append(fraction)
        edge.observe(index, row, frame)
        if "strip" in source:
            tile = picture(source["strip"])
        else:
            # A clamped return can be present only in the full-frame trace.
            tile = frame[y:y+height, x:x+width].copy()
        if tile.shape != (height, width, 3):
            raise ValueError(f"Unexpected tile dimensions at frame {index}")
        tiles.append(tile)
    model = SeaModel.perimeter(tiles, cells)
    image, meta = stitch_zoom_grid(
        tiles, cells, np.asarray(case["rect"], dtype=np.float64), step=tuple(case["step"]),
        canvas_limit=(9216, 8192), south=edge, scale=1., model=model,
    )
    rows, columns = case["layout"]
    borders = cropped_border_ratios(image, rows, columns, 1., model=model)
    if max(borders.values()) >= .12 or (image.max(axis=2) <= 6).any():
        raise ValueError("Incomplete panorama")
    with np.load(io.BytesIO(_read(root, case["terrain"])), allow_pickle=False) as grid:
        beach, tidal = grid["beach"], grid["tidal"]
        match = register_scan(
            clean_scan_player(image, 1.), MapObjectResult(), beach,
            terrain=grid["height"], overrides=default_overrides(),
        )
    if match is None or match.shoreline_coverage(beach) < .99:
        raise ValueError("Shoreline could not be verified")
    count = match.check_coastal_cells(beach, tidal)
    alignment = match.alignment.describe()
    if case.get("requires_dock") and "dock_beyond" not in alignment.get("coast", {}):
        raise ValueError("Missing dock evidence")
    quality = meta["stitch_quality"]
    return {
        "lighting": case["lighting"], "weather": case["weather"], "source": case["source"],
        "tiles": len(tiles), "minimum_zoom": min(zooms), "row_support": quality["row_support"],
        "max_error_px": quality["residual_max_px"], "retained": quality["retained"],
        "south_px": quality.get("south_extension_px", 0), "borders": borders,
        "coast": alignment.get("coast"), "beach_iou": alignment["beach_iou"],
        "tidal_centers": count, "image_sha256": hashlib.sha256(image.tobytes()).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    if catalog["version"] != 1:
        parser.error("Unsupported catalog version")
    for name in args.cases or catalog["cases"]:
        result = replay(args.root, catalog["cases"][name])
        print(json.dumps({"case": name, **result}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
