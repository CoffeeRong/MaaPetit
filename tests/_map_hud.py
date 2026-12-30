"""Draw the M-map slider and exercise real zoom steps in offline scan tests."""
from __future__ import annotations

from types import SimpleNamespace

import cv2
import numpy as np


def draw_zoom(frame: np.ndarray, level: int, scale: float = 1., steps: int = 7) -> None:
    top = round(375 - 122 * level / steps)
    rail = slice(round(35 * scale), round(58 * scale))
    frame[260:403, rail] = (40, 37, 46)
    frame[top:403, rail] = (93, 199, 244)
    frame[top:top + 24, round(30 * scale):round(64 * scale)] = (93, 199, 244)
    frame[top + 13:top + 20, round(43 * scale):round(51 * scale)] = (64, 154, 196)


def zoom_sequence(scene: np.ndarray) -> list[np.ndarray]:
    # The session supplies the first minimum view. Confirm it once, then
    # simulate eight zoom-in taps and the second settled maximum view.
    frames = []
    for level in range(8):
        frame = scene.copy()
        draw_zoom(frame, level)
        frames.append(frame)
    return frames + [frames[-1]] * 2


def badge(frame, x, name="Maple", *, y=270, pointer=True, hs=1., score=.96):
    label = frame[y:y+20, x-20:x+20].copy()
    for thickness, color in ((4, (55, 55, 58)), (1, (248, 248, 248))):
        cv2.putText(label, "AB", (4, 16), cv2.FONT_HERSHEY_SIMPLEX, .56, color, thickness, cv2.LINE_AA)
    half = round(20 * hs)
    frame[y:y+20, x-half:x+half] = cv2.resize(label, (half*2, 20))
    if pointer:
        corners = np.array([[35, 0], [20, -14], [20, 14]]) * (hs, 1.) + (x, y+42)
        cv2.fillConvexPoly(frame, np.round(corners).astype(np.int32), (40, 162, 250))
    return SimpleNamespace(text=name, score=score, box=(x-half, y, half*2, 20))
