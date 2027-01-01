"""Local foliage evidence on scans that lack a complete conifer silhouette."""
from __future__ import annotations

from collections.abc import Iterator

import cv2
import numpy as np

from maapetit.agent.img_types import F32Array, Frame, MaskBool

Box = tuple[int, int, int, int]


def _seams(signal: F32Array, radius: int, core: int, pigment: Frame | None = None) -> F32Array:
    """Require contrast at *both* edges. A single roof ridge cannot vote."""
    strip = cv2.blur(signal, (1, core))
    edge = cv2.erode(strip, np.ones((1, 3), np.uint8))
    contrast = np.asarray(cv2.blur(strip, (core, 1)), dtype=np.float32)
    if pigment is not None:
        # A sunlit outer edge can meet equally bright pale sand. Its
        # saturation drop is still measurable independently of the dark seam.
        pale = cv2.erode(cv2.blur(pigment, (1, core)), np.ones((1, 3), np.uint8))
        shade = cv2.blur(pigment, (core, core))[:, radius:-radius]
        center = contrast[:, radius:-radius]

        def measure(side: slice) -> F32Array:
            color = cv2.subtract(shade, pale[:, side]) * np.float32(.5)
            return np.maximum(center-edge[:, side], color)

        center[:] = np.minimum(measure(slice(None, -2*radius)), measure(slice(2*radius, None)))
    else:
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
    rooted = set()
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
            rooted.add((x, y))
    # A strip of grass can connect distant switchback corners. Only nearby
    # faces sharing independent stems can justify an occluded interior.
    for group in _neighbors(faces, radius, staggered=True):
        bases = rooted.intersection(group)
        if len(bases) >= 2 and max(y for _, y in bases) >= max(y for _, y in group)-radius:
            yield from group


def _neighbors(
    faces: list[tuple[int, int]], r: int, *, staggered: bool = False,
) -> Iterator[list[tuple[int, int]]]:
    """Contiguous measured positions. No filling gaps with extrapolated centers."""
    span = (2.4 if staggered else 2.7) * r
    remaining = set(faces)
    for start in faces:
        if start not in remaining:
            continue
        remaining.remove(start)
        found = [start]
        for x, y in found:
            near = [(a, b) for a, b in remaining
                    if (staggered or abs(y-b) <= .65*r)
                    and max(abs(x-a), abs(y-b)) < span and (x-a)**2+(y-b)**2 > (1.35*r)**2]
            found.extend(near)
            remaining.difference_update(near)
        if len(found) >= 4:
            yield found


def _ribbons(hsv: Frame, valid: MaskBool, r: int) -> Iterator[Box]:
    """Look only near long, sunlit strips over a shadow, regardless of hue breaks."""
    step = max(1, r//4)
    hue, sat, val = cv2.split(hsv[::step, ::step])
    seeds = valid[::step, ::step] & (hue >= 4) & (hue <= 83) & (sat >= 100) & (val >= 120)
    drop = round(1.45*r/step)
    seeds[-drop:] = False
    seeds[:-drop] &= cv2.subtract(val[:-drop], val[drop:]) > 40
    side = round(.5*r/step)
    mask = cv2.morphologyEx(seeds.astype(np.uint8), cv2.MORPH_OPEN, np.ones((side, side), np.uint8))
    cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, round(1.35*r/step)), np.uint8), dst=mask)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    for x, y, w, h, area in stats[1:]:
        if w*step >= 5*r and .55*r <= h*step <= 6*r and area >= .28*w*h:
            yield int(x*step), int(y*step), int(w*step), int(h*step)


def _face_type(patch: Frame, r: int) -> str:
    """The shadow, interior highlights and rim must belong to this one face."""
    half = r//2
    strip = patch[:, r-half:r+half+1]
    inside, base = strip[r-half:r+half+1], strip[r+round(1.18*r):r+round(1.78*r)]
    hue, sat, val = np.median(inside, axis=(0, 1))
    lower, strength, shade = np.median(base, axis=(0, 1))
    if val < 125 or sat < 100 or strength < 88:
        return ""
    if hue >= 40:
        # A pine still has a dark green skirt even when no trunk is exposed.
        if lower >= 23 and val-shade > 47 and np.std(inside[:, :, 2].mean(axis=0)) > 1:
            return "plain"
        return ""
    if lower >= 33:
        return ""
    if val - shade < 36:
        # A clipped golden crown can have a sunlit trunk, separated by
        # a dark waist. Solid yellow panels have neither feature.
        waist = strip[r+round(.8*r):r+round(1.3*r), :, 2]
        # White balance may lower saturation on the top while the exposed
        # stem stays bright. Require both a darker neck and the warm stem.
        warm_stem = hue >= 22 and lower < hue and strength >= 232
        if val < 239 or (sat < 232 and not warm_stem) or waist.mean(axis=1).min() > shade-28:
            return ""
    if hue < 22:
        # Blossom centers must be redder and more saturated than the petals.
        h, s = inside[:, :, 0], inside[:, :, 1]
        if np.mean((h < 14) & (s > 165)) < .12 or np.mean((h >= 15) & (s < 176)) < .12:
            return ""
    else:
        # A sloping bright wall also varies laterally. Look for pale flecks
        # on the lit face, excluding a half-shadow at the end of a strip.
        variation = np.std(inside[:, :, 1].mean(axis=0))
        if variation > 20 or val < 160:
            return ""
        if sat >= 246:
            # A fully saturated lower rim without the bright top is not
            # another face underneath the same clipped crown.
            if val < 239:
                return ""
        elif variation < 1.5 or np.mean(np.abs(inside[:, :, 1]-sat) > 10) < .04:
            return ""
    return "fruit"


def touching_rows(image: Frame, hsv: Frame, valid: MaskBool, scale: float) -> Iterator[tuple[Box, str]]:
    """Find individual peaks along single-file rows. Spacing never inserts a tree."""
    r = round(10*scale)
    if r < 4 or min(valid.shape) < 4*r:
        return
    for x0, y0, w, h in _ribbons(hsv, valid, r):
        left, top = max(0, x0-2*r), max(0, y0-2*r)
        roi = np.s_[top:y0+h+2*r, left:x0+w+2*r]
        pixels = hsv[roi]
        # Red clips on yellow foliage, green darkens inside a flower.
        signal = np.asarray(cv2.addWeighted(
            image[roi][:, :, 1], .55, pixels[:, :, 2], .45, 0, dtype=cv2.CV_32F,
        ), dtype=np.float32)
        hue, sat, val = cv2.split(pixels)
        # Use red-channel luminance across warm petals. A red bud is a
        # positive center, whereas its green-channel dip resembles a seam.
        warm = (hue < 22) & (sat < 235) & (val > 164)
        boost = np.maximum(sat[warm].astype(np.float32)-153., 0.)
        signal[warm] = np.minimum(255., val[warm] + boost*np.float32(.62))
        signal[(sat < 101) | ~valid[roi]] = 0.
        core = 2*(r//2)+1
        sides = _seams(signal, r, core, sat)
        light = cv2.blur(signal, (core, core))
        drop = round(1.45*r)
        fall = light[:-drop]-light[drop:]
        ends = _seams(signal.T, r, core).T
        score = np.minimum(sides[:-drop], 72.) + np.minimum(fall, 95.) * .3
        score += np.clip(ends[:-drop], 0., 55.) * .65
        high = cv2.dilate(light, np.ones((2*r+1, 1), np.uint8))
        score -= (high[:-drop]-light[:-drop]) * .95
        score[(sides[:-drop] < 10) | (fall < 28) | (light[:-drop] < .90*high[:-drop])] = 0.
        high = cv2.dilate(score, np.ones((2*r+1, 2*r+1), np.uint8))
        _, _, _, centers = cv2.connectedComponentsWithStats(((score == high) & (score > 0)).astype(np.uint8))
        hits: dict[tuple[int, int], str] = {}
        for cx, cy in centers[1:]:
            x, y = left+round(float(cx)), top+round(float(cy))
            if x < r or x+r > valid.shape[1] or y < r or y+2*r > len(valid):
                continue
            if not x0-r <= x <= x0+w+r or not y0-r//2 <= y <= y0+h+r//2:
                continue
            face = np.s_[y-r:y+2*r, x-r:x+r]
            if valid[face].all() and (species := _face_type(hsv[face], r)):
                hits[x, y] = species
        for group in _neighbors(list(hits), r):
            for x, y in group:
                species = hits[x, y]
                if species == "plain" and not any(
                    (x, y) != (a, b) and abs(x-a) < 2.7*r and hits[a, b] == species for a, b in group
                ):
                    # The grass between two isolated fruit trees has no adjacent tip.
                    continue
                yield (x-r, y-r, 2*r, 2*r), species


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
