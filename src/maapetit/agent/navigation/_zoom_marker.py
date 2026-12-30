"""Measure an orange direction pointer relative to one outlined M-map nameplate."""
from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

from maapetit.agent.img_types import Frame

Point = tuple[float, float]
Box = tuple[int, int, int, int]
_MAX_ORBIT = 36


class ConflictingPointers(ValueError):
    """Two distinct cones cannot be treated as one occluded direction."""


@dataclass(frozen=True)
class ZoomMarker:
    plate: Box
    center: Point
    heading: float

    @property
    def feet(self) -> Point:
        # In the normalized 720p max view the name floats above the avatar.
        # Offsetting the orange pointer instead moves the fix as the player turns.
        x, y, w, h = self.plate
        return x + w / 2, y + h / 2 + 45

    def same_plate(self, current: Frame, reference: Frame) -> bool:
        if reference.shape != current.shape:
            return False
        x, y, w, h = self.plate
        if min(x, y) < 0 or min(w, h) < 1 or y + h > current.shape[0] or x + w > current.shape[1]:
            return False
        crop = current[y:y+h, x:x+w]
        if float(crop.std()) < 5:
            return np.array_equal(crop, reference[y:y+h, x:x+w])
        score = cv2.matchTemplate(reference[y:y+h, x:x+w], crop, cv2.TM_CCOEFF_NORMED)
        return float(score[0, 0]) >= .8

    def confirmed_by(self, frame: Frame, horizontal_scale: float) -> bool:
        other = read_zoom_marker(frame, self.plate, horizontal_scale)
        return (other is not None and math.dist(self.center, other.center) <= 4
                and abs((self.heading - other.heading + 180) % 360 - 180) <= 15)


def _pointer(mask: Frame, origin: Point, scale: float, *, min_radius: float) -> tuple[Point, float] | None:
    _, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
    matches = []
    for index, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if not (90 <= area / scale <= 365 and 11 <= w / scale <= 31 and 10 <= h <= 29):
            continue
        if x == 0 or y == 0 or x + w == mask.shape[1] or y + h == mask.shape[0]:
            continue
        center = (centers[index] - origin) / (scale, 1)
        if not min_radius <= math.hypot(*center) <= _MAX_ORBIT:
            continue
        points = np.argwhere(labels == index)[:, ::-1].astype(np.float32)
        points[:, 0] /= scale
        _, triangle = cv2.minEnclosingTriangle(points)
        if triangle is None:
            continue
        vertices = triangle.reshape(3, 2)
        # The broad vertex faces forward. A merged field edge or a near
        # equilateral blob has no reliable base, even with a clear nameplate.
        lengths = np.linalg.norm(vertices[[1, 2, 0]] - vertices[[2, 0, 1]], axis=1)
        short, middle, base = sorted(lengths)
        if base < 1.09 * middle or short < 0.6 * middle:
            continue
        tip = vertices[lengths.argmax()] - centers[index] / (scale, 1)
        direction = math.atan2(tip[0], -tip[1])
        orbit = math.atan2(center[0], -center[1])
        if abs(math.remainder(direction - orbit, math.tau)) <= math.radians(35):
            mx, my = centers[index]
            matches.append(((float(mx), float(my)), direction))
    if len(matches) > 1:
        raise ConflictingPointers
    return matches[0] if matches else None


def _sand_votes(hsv: Frame, origin: Point, scale: float, overview: bool) -> list[tuple[Point, float]]:
    # Sand can be as saturated as the regular pointer mask. Estimate its
    # chroma away from the avatar and keep only the distinctly orange core.
    border = np.concatenate((hsv[:, :8], hsv[:, -8:])).reshape(-1, 3)
    h, s, v = border.T
    sand = (h >= 15) & (h <= 29) & (s >= 80) & (v >= 135)
    if np.count_nonzero(sand) < .3 * len(border):
        return []
    baseline = int(np.median(s[sand]))
    votes = []
    for excess in (52, 60, 68, 76, 84):
        threshold = max(155, baseline + excess)
        if threshold > 255:
            break
        mask = cv2.inRange(hsv, np.array((7, threshold, 128), np.uint8), np.array((22, 255, 255), np.uint8))
        # In the overview a one-pixel nameplate shift changes a short
        # orbit appreciably. The contour, heading and vote checks still apply.
        hit = _pointer(mask, origin, scale, min_radius=8 if overview else 13)
        if hit is not None:
            votes.append(hit)
    return votes


_HALF_WINDOW = 48


def _marker_center(plate: Box) -> Point:
    x, y, w, h = plate
    return x + w / 2, y + h / 2 + 32


def shared_pointer_area(first: Box, second: Box, scale: float) -> bool:
    """Only intersecting marker orbits can claim the same center, even if the crops overlap."""
    x, y = _marker_center(first)
    u, v = _marker_center(second)
    return scale <= 0 or math.hypot((x - u) / scale, y - v) <= 2 * _MAX_ORBIT


def read_zoom_marker(
    frame: Frame, plate: Box | None, horizontal_scale: float, *, overview: bool = False,
) -> ZoomMarker | None:
    try:
        return measure_pointer(frame, plate, horizontal_scale, overview=overview)
    except ConflictingPointers:
        return None


def measure_pointer(
    frame: Frame, plate: Box | None, horizontal_scale: float, *, overview: bool = False,
) -> ZoomMarker | None:
    """Vote over separate orange cores so soil, shadows and highlights cannot steer a turn."""
    if plate is None or horizontal_scale <= 0:
        return None
    if not 6 <= plate[3] <= 32:  # Large OCR search regions are not measured name boxes.
        return None
    cx, cy = _marker_center(plate)
    half = round(_HALF_WINDOW * horizontal_scale)
    x0, y0 = max(0, round(cx) - half), max(0, round(cy) - _HALF_WINDOW)
    roi = frame[y0:round(cy) + _HALF_WINDOW, x0:round(cx) + half]
    if roi.size == 0:
        return None
    origin = (cx - x0, cy - y0)
    votes = []
    # At minimum zoom the pointer covers fewer pixels. Glare and sampling
    # can dull its red core, especially against a plot of ochre soil.
    cores = ((230, 180, 80), (235, 186, 96), (240, 192, 96), (244, 180, 110), (233, 194, 110))
    if overview:
        cores += ((212, 176, 60), (222, 185, 86), (228, 192, 95))
    for red, green, blue in cores:
        mask = cv2.inRange(roi, np.array((0, 116, red), np.uint8), np.array((blue, green, 255), np.uint8))
        hit = _pointer(mask, origin, horizontal_scale, min_radius=10 if overview else 13)
        if hit is not None:
            votes.append(hit)
    if len(votes) < 3:
        # Snow glare desaturates the cone while vignetting darkens it. Keep
        # the same triangle and orbit checks at several chroma cutoffs. Never
        # pool votes across the two masks to manufacture a majority.
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        votes = []
        for saturation in (106, 114, 122, 130, 138):
            mask = cv2.inRange(hsv, np.array((8, saturation, 128), np.uint8), np.array((23, 255, 255), np.uint8))
            hit = _pointer(mask, origin, horizontal_scale, min_radius=10 if overview else 13)
            if hit is not None:
                votes.append(hit)
        if len(votes) < 3:
            votes = _sand_votes(hsv, origin, horizontal_scale, overview)
    if len(votes) < 3:
        return None
    centers, angles = zip(*votes, strict=True)
    mean = np.exp(1j * np.asarray(angles)).mean()
    if np.ptp(centers, axis=0).max() > 5:
        raise ConflictingPointers
    # One spatially consistent cone can have a noisy tip. Withhold its
    # direction while allowing the separate two-frame position check.
    if abs(mean) < 0.975:
        return None
    mx, my = np.median(centers, axis=0)
    return ZoomMarker(plate, (x0 + float(mx), y0 + float(my)), math.degrees(np.angle(mean)) % 360)
