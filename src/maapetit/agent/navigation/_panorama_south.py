"""Recover the last visible strip below the normal M-map viewport at the south stop."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

import cv2
import numpy as np

from maapetit.agent.game_view import desquash_frame
from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_water import SeaModel, open_water


# The largest valid rectangle may end above the last row's projected base.
_OVERLAP = 24
_WATER_CONTRAST = 42


@dataclass(frozen=True)
class SouthSamples:
    """Raw last-row observations, separate from the visible crop and navigable area."""

    viewport: tuple[int, int, int, int]
    scale: float
    inverse: Frame
    views: tuple[tuple[float, float, Frame], ...]

    def water_at(self, x: Frame, y: Frame) -> MaskBool:
        return self._observed(x, y).max(axis=2) > 6

    def _observed(self, x: Frame, y: Frame) -> Frame:
        pixels = np.zeros((*x.shape, 3), np.uint8)
        best = np.zeros(x.shape, np.float32)
        left, top, width, h = self.viewport
        count = np.zeros(x.shape, np.uint16)
        dry = np.zeros(x.shape, bool)
        for ox, oy, tail in self.views:
            if ox > x.max() or ox + width * self.scale <= x.min():
                continue
            points = np.dstack(((x-ox)/self.scale, (y-oy)/self.scale)).astype(np.float32)
            src = cv2.perspectiveTransform(points, self.inverse)
            sx, sy = src[:, :, 0], src[:, :, 1]
            valid = ((points[:, :, 0] >= 0) & (points[:, :, 0] < width)
                     & (sx >= 1) & (sx < width-2) & (sy >= h-_OVERLAP+1) & (sy < 576-top-2))
            valid &= ~((sx+left < 490) & (sy+top >= 493) & (sy+top <= 565))
            part = cv2.remap(tail, sx, sy-h+_OVERLAP, cv2.INTER_LINEAR)
            valid &= part.max(axis=2) > 6
            count += valid
            dry |= valid & ~open_water(part)
            distance = np.minimum(sx, width - sx)
            take = valid & (distance > best)
            pixels[take] = part[take]
            best[take] = distance[take]
        pixels[(count < 2) | dry] = 0
        return pixels

    def strip(self, shape: tuple[int, int], shown: int = 0) -> Frame | None:
        """Reproject only the unshown part of the last row. No synthetic fill."""
        height, width = shape
        if len(self.views) < 2 or not 0 < width <= 4096:
            return None
        tail_rows = math.ceil((576-self.viewport[1]-self.viewport[3])*self.scale)
        rows = min(height//8, tail_rows - shown, 160)
        if rows <= 0:
            return None
        result = np.zeros((rows, width, 3), np.uint8)
        for start in range(0, rows, 16):
            block = result[start:start+16]
            x, y = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(len(block), dtype=np.float32))
            block[:] = self._observed(x, y+height+start)
        seen = np.flatnonzero(np.any(result, axis=(1, 2)))
        return result[:seen[-1]+1] if len(seen) else None


class SouthEdge:
    """Keep only the southernmost row. Map controls are anchored to the left HUD."""

    def __init__(self, viewport: tuple[int, int, int, int], horizontal_scale: float) -> None:
        self._viewport = viewport
        self._scale = horizontal_scale
        self._row = -1
        self._tails: dict[int, Frame] = {}

    def observe(self, index: int, row: int, frame: Frame) -> None:
        x, y, w, h = self._viewport
        if row < self._row or frame.shape[0] != 720 or not 450 <= y + h <= 485:
            return
        if row > self._row:
            self._row = row
            self._tails.clear()
        # The next HUD row starts below 580. The tab bar at y=500..560
        # also needs to be masked before warping, including its rounded ends.
        strip = desquash_frame(frame[y+h-_OVERLAP:576], self._scale)
        if strip.shape[1] >= x + w:
            self._tails[index] = strip[:, x:x+w].copy()

    def with_originals(self, frames: dict[int, Frame]) -> SouthEdge:
        """Keep the south extension paired with the exact winning exposures."""
        original = SouthEdge(self._viewport, self._scale)
        original._row = self._row
        original._tails = self._tails.copy()
        for i in self._tails.keys() & frames.keys():
            original.observe(i, self._row, frames[i])
        return original

    def strips(self) -> dict[int, Frame]:
        """Last row, including the 24 px overlap, for lossless debug replay."""
        return dict(self._tails)

    def evidence(
        self, origins: dict[int, tuple[float, float]], rect: Frame, scale: float = 1.,
    ) -> SouthSamples:
        views: list[tuple[float, float, Frame]] = []
        if math.isfinite(scale) and scale > 0:
            for i, tail in self._tails.items():
                if i not in origins:
                    continue
                x, y = origins[i]
                if all(math.hypot(x-u, y-v) >= 12 * scale for u, v, _ in views):
                    views.append((x, y, tail))
        return SouthSamples(self._viewport, scale, np.linalg.inv(rect), tuple(views))

    def extend(self, image: Frame, origins: Sequence[tuple[int, int]], rect: Frame,
               crop: tuple[int, int, int, int], *, model: SeaModel | None = None) -> tuple[Frame, int, int]:
        x, y, width, h = self._viewport
        l, _, r, bottom = crop
        if len(self._tails) < 2:
            return image, 0, 0
        # The tile alignment stays in the original HUD-free 398 px viewport.
        # Continue its homography only below the verified crop.
        strip_h = 576 - y - h
        yy, xx = np.indices((strip_h + _OVERLAP, r - l), dtype=np.float32)
        pixels = np.zeros((*xx.shape, 3), np.uint8)
        best = np.full(xx.shape, -1., np.float32)
        tab = np.zeros(xx.shape, dtype=bool)
        reference = image[-4:].max(axis=2).mean(axis=0)
        for index, tail in self._tails.items():
            ox, oy = origins[index]
            start, end = max(0, ox-l), min(r-l, ox+width-l)
            if end <= start:
                continue
            window = np.s_[:, start:end]
            p = np.dstack([xx[window] + l-ox, yy[window] + bottom-oy])
            src = cv2.perspectiveTransform(p, np.linalg.inv(rect))
            sx, sy = src[:, :, 0], src[:, :, 1]
            valid = (sx >= 1) & (sx < width-2) & (sy >= h-_OVERLAP+1) & (sy < h+strip_h-2)
            covered = (sx + x < 490) & (sy + y >= 493) & (sy + y <= 565)
            tab[window] |= valid & covered
            valid &= ~covered
            part = cv2.remap(tail, sx, sy-h+_OVERLAP, cv2.INTER_LINEAR)
            # Match the already corrected exposure along the original seam.
            white = part[:4].max(axis=2).mean(axis=0)
            gain = np.clip(reference[start:end] / np.maximum(white, 8.), .86, 1.7)
            gain = cv2.GaussianBlur(gain[None, :], (41, 1), 9)
            part = np.clip(np.rint(part * gain[:, :, None]), 0, 255).astype(np.uint8)
            # Prefer the less vignetted view. Never blend a masked HUD pixel.
            weight = np.minimum(sx, width-1-sx) - (sx + x < 490) * 260
            weight += 300
            take = valid & (part.max(axis=2) > 6) & (weight > best[window])
            best[window][take] = weight[take]
            pixels[window][take] = part[take]
        valid = best >= 0
        bridged = _bridge_water(pixels, valid, tab, model=model)
        # Rectification trims a few more columns at the bottom. Choose the
        # largest rectangle. Discard at most 2% of the sides for extra rows,
        # including the blank corner where the original east strip ends.
        h0, w0 = image.shape[:2]
        best_area, left, right, end = h0 * w0, 0, w0, 0
        a, b = 0, w0
        for row, coverage in enumerate(valid, 1):
            gap = np.flatnonzero(~coverage)
            if len(gap):
                first = gap[gap < w0 // 2]
                last = gap[gap >= w0 // 2]
                if first.size:
                    a = max(a, int(first[-1])+1)
                if last.size:
                    b = min(b, int(last[0]))
            area = (h0+row) * (b-a)
            if a + w0-b > w0 * .02:
                break
            if area > best_area:
                best_area, left, right, end = area, a, b, row
        if not end:
            return image, 0, 0
        extended = np.vstack((image[:, left:right], pixels[:end, left:right]))
        return extended, left, int(bridged[:end, left:right].sum())


def _water_columns(samples: Frame, columns: Frame, model: SeaModel | None) -> MaskBool:
    """Check both visible edges of the tab before interpolating anything."""
    top, low = samples.astype(np.float32)
    similar = np.abs(top - low).max(axis=1) < _WATER_CONTRAST
    blue = open_water(samples).all(axis=0) & (top[:, 0] > top[:, 2]+12) & (low[:, 0] > low[:, 2]+12)
    if model is None:
        return blue & similar

    # A narrow reflection can brighten just one edge of the gap at night.
    # Require two independently verified columns bracketing it. Stay within
    # two 6 px sea samples and check continuity along each visible edge.
    learned = model.matches(samples)
    water = learned.all(axis=0)
    accepted = (blue | water) & similar
    # A highlight may fall just outside the learned cluster on one edge.
    # The opposite edge must still match, and both must be deep blue.
    supported = water | (blue & learned.any(axis=0))
    anchors = np.flatnonzero(water & similar)
    for i in np.flatnonzero(np.diff(anchors) > 1):
        a, b = anchors[i:i+2]
        if b - a - 1 > 12 or columns[b] - columns[a] != b - a:
            continue
        band = slice(a, b + 1)
        if supported[band].all() and np.ptp(samples[:, band], axis=1).max() < _WATER_CONTRAST:
            accepted[band] = True
    return accepted


def _bridge_water(
    image: Frame, valid: MaskBool, tab: MaskBool, *, model: SeaModel | None = None,
) -> MaskBool:
    """Interpolate only the western tab gap bracketed by observed open water."""
    missing = ~valid
    rows = np.arange(len(valid))[:, None]
    upper = np.argmax(missing, axis=0) - 1
    # Use the first real sample after the gap. A dark corner or a later hole
    # cannot be bridged just because there happens to be water farther away.
    lower = np.argmax(valid & (rows > upper), axis=0)
    gap = (rows > upper) & (rows < lower)
    x = np.flatnonzero((upper >= 6) & (lower > upper + 1) & ~(gap & ~tab).any(axis=0))
    x = x[x < min(480, image.shape[1] // 4)]
    bridged = np.zeros_like(valid)
    if not x.size:
        return bridged
    samples = image[np.stack((upper[x], lower[x])), x]
    ocean = _water_columns(samples, x, model)
    top, low = samples.astype(np.float32)
    fill = gap[:, x] & ocean
    ys, cols = np.nonzero(fill)
    xs = x[cols]
    mix = ((ys - upper[xs]) / (lower[xs] - upper[xs]))[:, None]
    image[ys, xs] = top[cols] + mix * (low[cols] - top[cols])
    valid[ys, xs] = True
    bridged[ys, xs] = True
    return bridged
