"""One per-scan water model for the M-map sweep, compositor and exposed rim."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool


def _quiet_rim(band: Frame) -> Frame:
    """Sample in map units so snow sparkle, the pier and sharp shorelines have little weight."""
    height, width = band.shape[:2]
    small = cv2.resize(band, (max(1, width//6), max(1, height//6)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    # Sobel on 8-bit input has integral responses. Compare their exact squared
    # lengths so SIMD square-root rounding cannot split ties at the percentile.
    dx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    dy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    energy = dx * dx + dy * dy
    quiet = energy <= min(36**2, max(5**2, float(np.percentile(energy, 65))))
    quiet &= small.max(axis=2) > 10
    return cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[quiet].astype(np.float32)


def _cluster(samples: Frame) -> tuple[Frame, float]:
    center = np.median(samples, axis=0)
    spread = np.linalg.norm(samples - center, axis=1)
    return center, float(np.percentile(spread, 75))


@dataclass(frozen=True, slots=True)
class SeaModel:
    """Fit deep water from the NW stop, then recheck against all exposed edges including the south."""

    lab: tuple[float, float, float]
    radius: float

    @classmethod
    def learn(cls, edges: Sequence[Frame], south: Sequence[Frame] = ()) -> SeaModel | None:
        if not edges:
            return None
        samples = np.concatenate([_quiet_rim(b) for b in edges])
        if len(samples) < 32:
            return None
        center, spread = _cluster(samples)
        if south and spread > 24:
            # A coast running into the frame can contaminate one or more sides. The dock
            # also occupies part of the southern band. Recheck its quieter blue half.
            lower = np.concatenate([_quiet_rim(b) for b in south])
            if len(lower) >= 32:
                alt, delta = _cluster(lower)
                if delta > 24:
                    blue = lower[lower[:, 2] <= np.percentile(lower[:, 2], 60)]
                    if len(blue) >= 24:
                        alt, delta = _cluster(blue)
                if delta < spread and np.linalg.norm(alt[1:]-center[1:]) < 22:
                    center, spread = alt, delta
        light, a, b = map(float, center)
        # Reject a neutral UI, sand, snow or grass even if it fills the entire border.
        if not (14 <= light <= 165 and 85 <= a <= 134 and 86 <= b <= 151):
            return None
        if (a >= 123 and b >= 124) or (b > 135 and (light > 108 or a < 104)):
            return None
        return cls((light, a, b), float(np.clip(1.45 * spread + 6, 14, 30)))

    @classmethod
    def northwest(cls, strip: Frame) -> SeaModel | None:
        return cls.learn((strip[2:34], strip[:, 2:34]))

    @classmethod
    def perimeter(cls, tiles: Sequence[Frame], cells: Sequence[tuple[int, int]]) -> SeaModel | None:
        if not tiles or len(cells) != len(tiles):
            return None
        rows: dict[int, list[tuple[int, int]]] = {}
        for i, (r, c) in enumerate(cells):
            rows.setdefault(r, []).append((c, i))
        edges = [tiles[i][2:34] for _, i in rows[min(rows)]]
        for row in rows.values():
            edges.extend((tiles[min(row)[1]][:, 2:34], tiles[max(row)[1]][:, -34:-2]))
        return cls.learn(edges, [tiles[i][-34:-2] for _, i in rows[max(rows)]])

    def matches(self, bgr: Frame) -> MaskBool:
        # A single frame spans bright open water and much darker corners. Limit
        # luminance influence while preserving the chroma distance to grass and sand.
        light, a, b = self.lab
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2Lab).astype(np.float32)
        dist = ((lab[:, :, 0]-light)*.36)**2 + (lab[:, :, 1]-a)**2 + (lab[:, :, 2]-b)**2
        green = bgr[:, :, 1].astype(np.int16)
        water = (green > 10) & (green > bgr[:, :, 2].astype(np.int16)+3)
        water &= (bgr[:, :, 0] > bgr[:, :, 2].astype(np.int16)-29) & (lab[:, :, 2] < 156)
        return water & (dist <= self.radius**2)

    def connected_shallows(self, bgr: Frame) -> MaskBool:
        """Additional water evidence for a finished coast, never for swipe stops or gap filling."""
        blue, green, red = cv2.split(bgr)
        shelf = (cv2.subtract(green, red) >= 24) & (cv2.subtract(red, blue) <= 12)
        return self._from_rim(bgr, shelf)

    def coastal_ambiguity(self, bgr: Frame) -> MaskBool:
        """Exclude continuous reflections from land fitting. These cannot certify navigable water."""
        # At sunset a green sea can turn olive across successive camera rows.
        # Allow weak red dominance along that gradient, but stop at warm sand,
        # neutral snow, invalid pixels and sharp banks.
        _, green, red = cv2.split(bgr)
        _, saturation, value = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
        tint = (cv2.subtract(red, green) <= 12) & (saturation >= 48) & (value > 10)
        return self._from_rim(bgr, tint)

    def _from_rim(self, bgr: Frame, candidates: MaskBool) -> MaskBool:
        # Only measured sea at the outer rim can seed a shelf. An inland
        # pond or a patch with a similar colour cannot confirm its neighbours.
        seeds = self.matches(bgr)
        seeds[3:-3, 3:-3] = False
        if not seeds.any():
            return seeds

        # Sunlit water can grade from blue to green. Break the path wherever
        # the local Lab step crosses a bank, pier, UI element or black edge.
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
        step = cv2.max(cv2.dilate(lab, cross) - lab, lab - cv2.erode(lab, cross))
        return _supported(candidates & (step.max(axis=2) <= 12), seeds, 64)


def _supported(candidates: MaskBool, seeds: MaskBool, minimum: int) -> MaskBool:
    # 断开窄桥，避免噪点把树冠或孤立的绿地连到海面。
    band = cv2.morphologyEx(candidates.astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    count, labels = cv2.connectedComponents(band)
    support = np.bincount(labels[seeds], minlength=count)
    support[0] = 0
    return support[labels] >= minimum


def open_water(bgr: Frame, *, model: SeaModel | None = None, continuous_shore: bool = False, shadow: bool = False) -> MaskBool:
    """补图只认明确海色。扫图暗角需亮部支持，成图侧边可沿连通海面延伸到浅水。"""
    hue, saturation, value = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    blue = (hue >= 80) & (hue <= 126) & ((saturation >= 135) | ((value <= 48) & (saturation >= 100)))
    contrast = cv2.subtract(bgr[:, :, 0], bgr[:, :, 2])
    teal = (hue < 80) & (saturation >= 135) & (contrast > 12)
    sea = blue | (teal & (hue >= 76))
    if model is not None:
        sea |= model.matches(bgr)
    if not (shadow or continuous_shore) or not sea.any():
        return sea
    dark = (hue >= 70) & (hue < 80) & (saturation >= 150) & (value <= 52) & (contrast >= 8)
    if shadow:
        return sea | _supported(sea | dark, sea & (value >= 48), 64)
    shallows = teal & (hue >= 66)
    if model is not None and model.lab[2] >= 134:
        # At sunset the blue channel clips to zero in cast shadows. These
        # pixels cannot seed water, end a swipe or fill a missing menu.
        shallows |= (hue >= 37) & (hue < 66) & (saturation >= 115) & (value >= 26) & (value <= 128)
    return sea | _supported(sea | dark | shallows, sea, 8)
