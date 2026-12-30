"""Keep one player identity while panning and zooming a registered M-map."""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from maapetit.agent.img_types import Frame
from ._player_adaptive import (
    AdaptivePlayerCandidate, AdaptivePlayerResult, clean_player_name_token, in_map_view, map_name_boxes,
)
from .nav_evidence import MarkerEvidence
from ._zoom_marker import Box, ConflictingPointers, Point, ZoomMarker, measure_pointer, shared_pointer_area


def registered_name(name: str | None, planet: str | None) -> str | None:
    """A single glyph in an old cache cannot distinguish two people."""
    token = clean_player_name_token(name, planet_name=planet)
    return token if len(token) >= 2 else None


def _outlined(frame: Frame, box: Box, hs: float) -> bool:
    """Look for light glyphs next to dark strokes, even on a white background."""
    x, y, w, h = box
    if not (7 <= h <= 32 and 7 * hs <= w <= 180 * hs):
        return False
    label = frame[y:y+h, x:x+w]
    if label.shape[:2] != (h, w):
        return False
    gray = cv2.cvtColor(label, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(label, cv2.COLOR_BGR2HSV)
    kernel = np.ones((5, 5), np.uint8)
    ink = (gray < 170) & (cv2.dilate(gray, kernel) - gray > 42)
    light = (hsv[:, :, 1] <= 85) & (hsv[:, :, 2] >= 175)
    strokes = light & (cv2.dilate(ink.astype(np.uint8), kernel) > 0)
    return bool(ink.mean() >= .06 and strokes.mean() >= .06 and
                strokes.any(axis=0).sum() >= .4 * w and strokes.any(axis=1).sum() >= .4 * h)


def _avatar_below(frame: Frame, box: Box, hs: float) -> bool:
    """Check the compact gold body under a max-zoom label, even if its cone is hidden."""
    x, y, w, h = box
    cx, cy = round(x + w / 2), round(y + h / 2) + 32
    half = round(24 * hs)
    if cx < half or cy < 24:
        return False
    crop = frame[cy-24:cy+24, cx-half:cx+half]
    if crop.shape[:2] != (48, 2 * half) or half < 6:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    seed = np.median(hsv[19:30, half-5:half+6], axis=(0, 1))
    hue, saturation, value = seed
    if not (13 <= hue <= 25 and 105 <= saturation <= 195 and 170 <= value <= 255):
        return False
    # Bound the connected body itself. A similarly coloured field extending
    # beyond the crop, a stair rail and a small arrow are all insufficient.
    tolerance = (5, 30, 35)
    mask = cv2.inRange(hsv, np.maximum(seed - tolerance, 0).astype(np.uint8),
                       np.minimum(seed + tolerance, 255).astype(np.uint8))
    _, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
    index = labels[24, half]
    if not index:
        return False
    left, top, width, height, area = stats[index]
    dx, dy = centers[index] - (half, 24)
    return bool(left > 0 and top > 0 and left + width < 2 * half and top + height < 48
                and 16 <= width / hs <= 29 and 16 <= height <= 29 and 270 <= area / hs <= 460
                and (dx / hs) ** 2 + dy ** 2 <= 25)


def _edge(box: Box, hs: float) -> Point | None:
    # An edge badge is only a pan hint. Its white arrow can blend into snow.
    x, y, w, h = box
    dx = float(x + w >= 1280 - 86 * hs) - float(x <= 92 * hs)
    dy = float(y + h >= 482) - float(y <= 90)
    return (dx, dy) if dx or dy else None


def _recover(frame: Frame, template: Frame, hs: float) -> Box | None:
    """Only recover a unique, outlined match with its own nearby pointer."""
    h, w = template.shape
    gray = cv2.cvtColor(frame[60:553], cv2.COLOR_BGR2GRAY)
    # OCR boxes include a few pixels of ground that change as the map
    # moves. Match the glyphs and restore the full box for the pointer.
    dx, dy = w // 12, h // 10
    glyphs = template[dy:h-dy, dx:w-dx]
    # Bound the integral images used by matchTemplate. Each possible origin
    # belongs to one strip. Its glyphs may overlap the next strip.
    rows, cols = glyphs.shape
    if rows < 1 or cols < 1 or cols > gray.shape[1]:
        return None
    left, top, right, bottom = gray.shape[1], gray.shape[0], 0, 0
    best, x, y = 0., 0, 0
    for start in range(0, len(gray) - rows + 1, 128):
        scores = cv2.matchTemplate(gray[start:start+128+rows-1], glyphs, cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(scores)
        if score < .85:
            continue
        if score > best:
            best, x, y = score, u, start+v
        a, b, width, height = cv2.boundingRect((scores >= .85).view(np.uint8))
        left, top = min(left, a), min(top, start+b)
        right, bottom = max(right, a+width), max(bottom, start+b+height)
    # Every passing location must fall inside the suppression box of the
    # global best. A second peak anywhere else still invalidates the match.
    if not best or left < x-w or top < y-h or right > x+w or bottom > y+h:
        return None
    box = (x - dx, y + 60 - dy, w, h)
    return box if in_map_view(frame, box, hs) and _outlined(frame, box, hs) else None


def _candidate(
    name: str, box: Box, pointer: ZoomMarker | None, detail: bool, source: str, score: float,
) -> AdaptivePlayerCandidate:
    # The pointer rotates around the avatar. Measure the body center for
    # panning and the feet for a fix, both relative to the stable plate.
    x, y, w, h = box
    foot = x + w / 2, y + h / 2 + (45 if detail else 32)
    return AdaptivePlayerCandidate(foot, pointer.center if pointer else None,
                                   pointer.heading if detail and pointer else None, score, source, name, box)


def _competes(name: str, box: Box, labels: list[tuple[str, Box]], scale: float) -> bool:
    return any(other.casefold() == name.casefold() or shared_pointer_area(box, rect, scale)
               for other, rect in labels)


class ScanPlayer:
    """Scope the trusted name to one open map and visual recovery to one zoom."""

    def __init__(self, name: str | None, planet: str | None, horizontal_scale: float):
        self.name = registered_name(name, planet)
        self._planet = planet
        self._scale = horizontal_scale
        self._templates: dict[bool, Frame] = {}
        self._unmatched: list[tuple[str, Box]] | None = None
        self.ambiguous = False
        self.status = "unobserved"
        self.unverified_plate: tuple[str, Box] | None = None
        self._hint_center: Point | None = None
        self._paired_hint = False
        self._evidence = MarkerEvidence()

    def reset_detail(self) -> None:
        """A discarded detail hypothesis must not train the following overview search."""
        self._templates.pop(True, None)
        self.unverified_plate = None

    def paired_hint(self) -> Point | None:
        """A unique, trusted full label may guide the lens, never the keyboard."""
        return self._hint_center if self._paired_hint else None

    def finish(self, outcome: str, elapsed_ms: dict[str, int]) -> None:
        """Associate the final decision with this player's own retained samples."""
        self._evidence.save(outcome, elapsed_ms)

    def overview_tile(self) -> Frame | None:
        """Only a fresh named pointer can seed the next map opening."""
        return self._templates.get(False)

    def _reject_conflict(self) -> None:
        self._hint_center, self._paired_hint = None, False
        self.ambiguous = True
        self.status = "reject=conflicting_pointers"

    def revisit(self, frame: Frame, tile: Frame) -> Point | None:
        """A prior crop can direct the lens on a missed reading. Never train from it."""
        if self._unmatched is None or not self.name:
            return None
        box = _recover(frame, tile, self._scale)
        if box is None:
            return None
        if _competes(self.name, box, self._unmatched, self._scale):
            self._reject_conflict()
            return None
        try:
            if not measure_pointer(frame, box, self._scale, overview=True):
                return None
        except ConflictingPointers:
            self._reject_conflict()
            return None
        self._evidence.remember(frame, box, "overview")
        x, y, w, h = box
        return x + w / 2, y + h / 2 + 32

    def observe(self, frame: Frame, ocr_fn: Any, *, detail: bool) -> AdaptivePlayerResult | None:
        self.ambiguous = False
        self._unmatched = None
        self.unverified_plate = None
        try:
            return self._observe(frame, ocr_fn, detail=detail)
        except ConflictingPointers:
            self._reject_conflict()
            return None

    def _observe(self, frame: Frame, ocr_fn: Any, *, detail: bool) -> AdaptivePlayerResult | None:
        hs = self._scale
        tokens = [hit for hit in map_name_boxes(frame, ocr_fn, self._planet, hs) if .65 <= hit[2] <= 1.]
        readings = [hit for hit in tokens if _outlined(frame, hit[1], hs)]
        labels = [(name, box) for name, box, _ in readings]
        prior = self._hint_center
        if not detail:
            self._hint_center, self._paired_hint = None, False
        choices: list[AdaptivePlayerCandidate] = []
        eligible = []
        guides: list[tuple[str, Point]] = []
        for name, box, score in readings:
            same = self.name is not None and name.casefold() == self.name.casefold()
            # A partial reading is only useful for one labelled pointer at
            # high zoom. It cannot select between two players or change names.
            if len(name) == 1 and len(labels) != 1:
                continue
            if self.name and not same and not (detail and len(name) == 1 and name in self.name):
                continue
            eligible.append((name, box, score))
            pointer = measure_pointer(frame, box, hs, overview=not detail)
            if pointer:
                choices.append(_candidate(name, box, pointer, detail, "arrow", 1.))
            elif direction := _edge(box, hs):
                if len(name) >= 2:
                    guides.append((name, direction))
            elif (same and detail and self._paired_hint and len(labels) == 1
                  and readings[0][2] >= .9 and _avatar_below(frame, box, hs)):
                # Only a candidate. The search still needs a prior real fix
                # and two independently registered views of the same body.
                choices.append(_candidate(name, box, None, detail, "covered", .8))
            elif same and self._templates and len(labels) == 1:
                # Recover position only after a pointer has verified the
                # player in this session. A cached name alone is insufficient.
                choices.append(_candidate(name, box, None, detail, "name_only", .8))

        if not eligible and self.name:
            # A positive reading outweighs a visual match even if its outline
            # was too weak for that reading to be a candidate itself.
            blockers = [(name, box) for name, box, _ in tokens]
            template = self._templates.get(detail)
            if template is not None:
                box = _recover(frame, template, hs)
                if box and _competes(self.name, box, blockers, hs):
                    self._reject_conflict()
                    return None
                if box:
                    pointer = measure_pointer(frame, box, hs, overview=not detail)
                    if pointer:
                        choices.append(_candidate(self.name, box, pointer, detail, "template", .85))
            elif not detail:
                self._unmatched = blockers
        phase = "detail" if detail else "overview"
        self.status = f"{phase}:plates={len(labels)},candidates={len(choices)},edges={len(guides)}"
        selected = None
        if len(eligible) == 1:
            name, box, _ = eligible[0]
            self._evidence.remember(frame, box, phase)
            selected = (name, box)
        elif len(eligible) > 1 and len(choices) == 1 and choices[0].name_bbox:
            selected = (choices[0].name, choices[0].name_bbox)
        if selected:
            # Weak outlines cannot establish identity, but an OCR reading
            # in the same orbit or with the same name can still contradict it.
            others = [(name, box) for name, box, _ in tokens]
            others.remove(selected)
            self.ambiguous = _competes(*selected, others, hs)
        if self.ambiguous or len(choices) > 1 or len(guides) > 1 or (self.name and len(eligible) > 1):
            self.ambiguous = True
            self.status += ",reject=ambiguous"
            return None
        if len(choices) == 1:
            picked = choices[0]
            box = picked.name_bbox
            if picked.source == "arrow" and box and len(picked.name) >= 2:
                self.name = self.name or picked.name
                x, y, w, h = box
                self._templates[detail] = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY)
            self.status += f",source={picked.source}"
            return AdaptivePlayerResult(
                found=True, foot_xy=picked.foot_xy, arrow_xy=picked.arrow_xy, source=picked.source,
                discovered_name=picked.name, selected_plate=box, candidates=tuple(choices), yaw_deg=picked.yaw_deg,
            )
        if not labels:
            self.status += ",reject=no_plate"
        elif not eligible:
            self.status += ",reject=identity"
        elif not guides:
            self.status += ",reject=pointer"
            # A fresh install can have no name yet. A complete, unique
            # plate may guide a recheck, but never seeds the identity cache.
            if not detail and len(eligible) == 1 and (self.name or len(labels) == 1):
                name, box, score = eligible[0]
                if len(name) >= 2:
                    self.unverified_plate = (name, box)
                if self.name and score >= .9:
                    x, y, w, h = box
                    point = (x + w / 2, y + h / 2 + 32)
                    self._hint_center = point
                    self._paired_hint = bool(prior and abs(prior[0] - point[0]) <= 6 * hs
                                             and abs(prior[1] - point[1]) <= 5)
        if not choices and len(guides) == 1:
            name, direction = guides[0]
            return AdaptivePlayerResult(
                found=False, offscreen=True, source="offscreen", discovered_name=name, offscreen_dir_xy=direction,
            )
        return None
