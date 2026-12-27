"""Draw the M-map slider and exercise real zoom steps in offline scan tests."""
from __future__ import annotations

import numpy as np


def draw_zoom(frame: np.ndarray, level: int, scale: float = 1., steps: int = 7) -> None:
    top = round(375 - 122 * level / steps)
    rail = slice(round(35 * scale), round(58 * scale))
    frame[260:403, rail] = (40, 37, 46)
    frame[top:403, rail] = (93, 199, 244)
    frame[top:top + 24, round(30 * scale):round(64 * scale)] = (93, 199, 244)
    frame[top + 13:top + 20, round(43 * scale):round(51 * scale)] = (64, 154, 196)


def zoom_sequence(scene: np.ndarray) -> list[np.ndarray]:
    frames = [scene.copy() for _ in range(8)]
    for level, frame in enumerate(frames):
        draw_zoom(frame, level)
    return [*frames, frames[-1]]
