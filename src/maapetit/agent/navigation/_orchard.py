"""Local foliage evidence on scans that lack a complete conifer silhouette."""
from __future__ import annotations

from collections.abc import Iterator

import cv2
import numpy as np

from maapetit.agent.img_types import F32Array, Frame, MaskBool

Box = tuple[int, int, int, int]


def _seams(signal: F32Array, radius: int, core: int) -> F32Array:
    """Require a brighter face than *both* edges. A single roof ridge cannot vote."""
    strip = cv2.blur(signal, (1, core))
    edge = cv2.erode(strip, np.ones((1, 3), np.uint8))
    contrast = np.asarray(cv2.blur(strip, (core, 1)), dtype=np.float32)
    contrast[:, radius:-radius] -= np.maximum(edge[:, :-2*radius], edge[:, 2*radius:])
    contrast[:, :radius] = contrast[:, -radius:] = 0
    return contrast


def _stems(hsv: Frame, valid: MaskBool) -> MaskBool:
    hue, sat, val = hsv.transpose(2, 0, 1)
    return valid & (hue < 34) & (sat >= 90) & (val < 170)


def _group(hsv: Frame, valid: MaskBool, member: MaskBool, radius: int) -> Iterator[tuple[int, int]]:
    """Locate actual faces, never fill the inferred spacing of a row.

    Occlusion can hide stems behind the next row. A group still needs at
    least two independent stems, as well as two-axis shading on each face.
    """
    hue, sat, val = hsv.transpose(2, 0, 1)
    foliage = valid & (hue >= 23) & (hue <= 52) & (sat >= 88) & (val >= 72)
    # The green seed omits yellow highlights and flowers. Expand only
    # through connected foliage with the greatest overlap with this seed.
    _, labels = cv2.connectedComponents(foliage.astype(np.uint8))
    hits = np.bincount(labels[member & foliage])
    if not len(hits):
        return
    member = labels == int(hits.argmax())
    signal = val.astype(np.float32) - sat * np.float32(.3)
    signal[~foliage] = 70
    half = round(.55 * radius)
    core = 2 * half + 1
    left = _seams(signal, radius, core)
    up = _seams(signal.T, radius, core).T
    # A flower at the center can be darker than the seam. In the front
    # row favour an exposed stem directly below the face over a lateral gap.
    window = (2 * round(.35 * radius) + 1, 2 * round(.45 * radius) + 1)
    support = cv2.blur(_stems(hsv, valid).astype(np.float32), window)
    offset = round(1.55 * radius)
    score = np.minimum(left, 65) + np.minimum(up, 65)
    score[:-offset] += 128 * support[offset:]
    score = cv2.GaussianBlur(score, (0, 0), .15 * radius)
    coverage = cv2.blur(foliage.astype(np.float32), (core, core))
    score[~member | (left < 8) | (up < 8) | (coverage < .96) | (cv2.blur(sat, (core, core)) < 105)] = 0
    peaks = cv2.dilate(score, np.ones((2*radius+1, 2*radius+1), np.uint8))
    _, _, _, centers = cv2.connectedComponentsWithStats(((score == peaks) & (score > 0)).astype(np.uint8))
    faces: list[tuple[int, int]] = []
    rooted = []
    for cx, cy in centers[1:]:
        x, y = round(float(cx)), round(float(cy))
        if y + offset >= len(score) or not score[y, x]:
            continue
        middle = signal[y-half:y+half+1, x-half:x+half+1]
        # A flat fence panel can also have two seams and posts below it.
        if not .5 <= np.std(middle.mean(axis=0)) <= 15:
            continue
        faces.append((x, y))
        if support[y+offset, x] >= .18:
            rooted.append(y)
    # Two exposed ends of staggered rows cannot vouch for a clipped front row.
    if len(rooted) >= 2 and len(faces) >= 4 and max(rooted) >= max(y for _, y in faces) - radius:
        yield from faces


def _supported_stem(hsv: Frame, valid: MaskBool, box: Box, r: int) -> bool:
    x, y, w, h = box
    y += h
    below = np.s_[y:y+r, x+w//4:x+w-w//4]
    visible = valid[below]
    if len(visible) != r or not visible.all():
        return False
    stem = _stems(hsv[below], visible)
    if stem[:round(.65*r)].mean() >= .15:
        return True
    # A neighboring crown can hide the upper trunk. Require an exposed
    # segment *and* a narrow shadow between two brighter flanks.
    if (stem.mean() < .1 or x < r or x+w+r > hsv.shape[1]
            or not valid[y:y+r, x-r:x+w+r].all()):
        return False
    shade = np.median(hsv[below][:, :, 2])
    strip = hsv[y:y+r, :, 2]
    return bool(min(np.median(strip[:, x-r:x]), np.median(strip[:, x+w:x+w+r])) > shade+30)


def orchard_boxes(
    hsv: Frame, valid: MaskBool, parts: list[tuple[Box, MaskBool]], scale: float,
) -> Iterator[Box]:
    """Use the normalized cell as the search radius, never as evidence of a tree."""
    r = round(10 * scale)
    if r < 4:
        return
    for (x, y, w, h), mask in parts:
        if 1.5*r <= min(w, h) and max(w, h) <= 2.8*r and .75 <= w/h <= 1.32 and mask.mean() >= .70:
            if not _supported_stem(hsv, valid, (x, y, w, h), r):
                continue
            pixels = hsv[y:y+h, x:x+w][mask]
            hue, sat, val = np.median(pixels, axis=0)
            if 30 <= hue <= 46 and 105 <= sat <= 205 and val >= 155 and pixels[:, 2].std() >= 9:
                yield x, y, w, h
        elif w >= 5*r and h >= 3*r and mask.mean() >= .40:
            left, top = max(0, x-r), max(0, y-2*r)
            roi = np.s_[top:y+h+2*r, left:x+w+r]
            # Keep context for contrast and stems around the seed.
            member = np.zeros(valid[roi].shape, bool)
            member[y-top:y-top+h, x-left:x-left+w] = mask
            for cx, cy in _group(hsv[roi], valid[roi], member, r):
                yield left + cx - r, top + cy - r, 2*r, 2*r


def shaded_tips(hsv: Frame, valid: MaskBool, scale: float) -> Iterator[Box]:
    """On cool grass the lower half of a conifer can be as blue as the sea.

    Find small highlights on a decimated plane. In full-resolution pixels a
    tip must outshine both sides above a darker, narrower shaded base. A
    straight cliff fails the lateral check, regardless of its contrast.
    """
    r = round(10 * scale)
    if r < 4:
        return
    step = max(1, r//4)
    hue, sat, value = cv2.split(hsv[::step, ::step])
    span = round(4*r/step)
    cap = (valid[::step, ::step] & (hue >= 48) & (hue <= 88) & (sat > 107) & (value > 125)
           & (cv2.subtract(value, cv2.blur(value, (span, span))) >= 35))
    _, _, stats, _ = cv2.connectedComponentsWithStats(cap.astype(np.uint8))
    half = r//2
    tips = []
    for x0, y0, w, h, area in stats[1:]:
        if (min(w, h)*step < .6*r or max(w, h)*step > 2.5*r
                or area*step**2 < .65*r*r or area < .46*w*h):
            continue
        x, y = int((2*x0+w-1)*step//2), int((2*y0+h-1)*step//2)
        if x < 2*r or x+2*r > hsv.shape[1] or y < r or y+3*r > hsv.shape[0]:
            continue
        region = np.s_[y-r:y+3*r, x-2*r:x+2*r]
        if not valid[region].all():
            continue
        patch = hsv[region]
        core = patch[:, 2*r-half:2*r+half]
        tip, base = (np.median(pixels, axis=(0, 1)) for pixels in (core[r-half:r+half], core[2*r:3*r]))
        # A shadow on bare stone loses saturation. Foliage remains saturated.
        if (tip[2]-base[2] < 55 or min(tip[1], base[1]) < 100
                or base[1] < .85*tip[1] or not 60 <= base[0] <= 107):
            continue
        sides = patch[:, :, 2]
        rim = max(np.median(side) for side in (sides[r-half:r+half, :r], sides[r-half:r+half, -r:]))
        flank = max(np.median(side) for side in (sides[2*r:3*r, :half], sides[2*r:3*r, -half:]))
        if (125 < rim < tip[2]-16 and flank > base[2]+14
                and not any(abs(x-r-half-a) < 1.5*r and abs(y-r-b) < 2*r for a, b, _, _ in tips)):
            tips.append((x-r-half, y-r, 3*r, 4*r))
    if len(tips) >= 4:
        yield from tips
