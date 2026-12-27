"""M 地图边沿的海色与菜单遮挡两端的海水样本。"""
from __future__ import annotations

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool


def open_water(bgr: Frame, *, continuous_shore: bool = False) -> MaskBool:
    """兼容暗角里的青色海水。补图采样只认明确的海色，不对孤立绿地插值。"""
    hue, saturation, value = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    blue = (hue >= 80) & (hue <= 126) & ((saturation >= 135) | ((value <= 48) & (saturation >= 100)))
    teal = (hue < 80) & (saturation >= 135) & (cv2.subtract(bgr[:, :, 0], bgr[:, :, 2]) > 12)
    sea = blue | (teal & (hue >= 76))
    if not continuous_shore or not sea.any():
        return sea
    # 浅水比深海偏绿。只在扫描边沿接纳与已知海面成片相连的区域，
    # 先断开窄桥，避免一个噪点把树冠或大片草地连到海面。
    shallow = teal & (hue >= 66) & ~sea
    if not shallow.any():
        return sea
    band = cv2.morphologyEx((sea | shallow).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    count, labels = cv2.connectedComponents(band)
    support = np.bincount(labels[sea], minlength=count)
    support[0] = 0
    return sea | (support[labels] >= 8)
