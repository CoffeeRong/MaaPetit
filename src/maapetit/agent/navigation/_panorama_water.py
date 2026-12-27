"""M 地图边沿的海色与菜单遮挡两端的海水样本。"""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool


def _connected(sea: MaskBool, candidates: MaskBool, seeds: MaskBool, minimum: int) -> MaskBool:
    # 断开窄桥，避免噪点把树冠或孤立的绿地连到海面。
    band = cv2.morphologyEx((sea | candidates).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    count, labels = cv2.connectedComponents(band)
    support = np.bincount(labels[seeds], minlength=count)
    support[0] = 0
    return sea | (support[labels] >= minimum)


def open_water(bgr: Frame, *, continuous_shore: bool = False, shadow: bool = False) -> MaskBool:
    """补图只认明确海色。扫图暗角需亮部支持，成图侧边可沿连通海面延伸到浅水。"""
    hue, saturation, value = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    blue = (hue >= 80) & (hue <= 126) & ((saturation >= 135) | ((value <= 48) & (saturation >= 100)))
    contrast = cv2.subtract(bgr[:, :, 0], bgr[:, :, 2])
    teal = (hue < 80) & (saturation >= 135) & (contrast > 12)
    sea = blue | (teal & (hue >= 76))
    if not (shadow or continuous_shore) or not sea.any():
        return sea
    dark = (hue >= 70) & (hue < 80) & (saturation >= 150) & (value <= 52) & (contrast >= 8)
    if shadow:
        return _connected(sea, dark, sea & (value >= 48), 64)
    return _connected(sea, dark | (teal & (hue >= 66)), sea, 8)
