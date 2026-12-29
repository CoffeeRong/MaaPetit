"""在已配准的地图上关联树冠和树干，显示坐标与站位坐标分别保留。"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool
from .game_cache import GameCacheWorld
from .map_objects import MapObjectResult, TreeObject, TreeSpecies
from .tree_anchors import trunk_candidates
from ._scan_views import ScanViews
from .scan_alignment import ScanAlignment


@dataclass(frozen=True)
class _Canopy:
    box: tuple[int, int, int, int]
    species: TreeSpecies
    confidence: float

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.box
        return x + w * .5, y + h * .56


def _silhouettes(patch: Frame) -> list[MaskBool]:
    # 两侧半格估计局部底色。暖色、针叶和积雪分开，避免相邻草地连成大块。
    band = patch.shape[1] // 10
    bg = np.median(np.concatenate((patch[:, :band], patch[:, -band:])), axis=(0, 1))
    fg = np.max(np.abs(patch.astype(np.float32) - bg), axis=2) >= 25
    hue, sat, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    colored = fg & (sat >= 55) & (value >= 60)
    return [
        colored & (hue >= 45) & (hue <= 88),
        colored & (hue >= 29) & (hue < 45),
        colored & (hue >= 18) & (hue < 29),
        colored & ((hue < 18) | (hue >= 163)),
        fg & (sat < 53) & (value >= 195),
    ]


def _lit_crown(image: Frame, foot: tuple[float, float], unit: int) -> _Canopy | None:
    """A saturated crown may have a flat top. Check the shadow beneath it.

    Require an isolated trunk from both navigation surfaces. Opening the
    colour masks separates crowns from thin fences and shadows at sunset.
    """
    left, top = round(foot[0] - 4 * unit), round(foot[1] - 5 * unit)
    if min(left, top) < 0 or top + 7 * unit > image.shape[0] or left + 8 * unit > image.shape[1]:
        return None
    patch = image[top:top + 7 * unit, left:left + 8 * unit]
    hue, sat, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    diameter = 2 * max(1, round(unit / 8)) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
    best = None
    # A sunlit face can touch an ochre cliff or fence. Isolate its
    # saturated core separately from the paler outer silhouette.
    yellow = (hue >= 20) & (hue <= 45)
    blossom = (hue >= 3) & (hue <= 21)
    for mask in (
        yellow & (hue >= 28) & (sat >= 96) & (value >= 145),
        yellow & (hue <= 31) & (sat >= 178) & (value >= 178),
        blossom & (sat >= 56) & (value >= 149),
        blossom & (hue <= 19) & (sat >= 96) & (value >= 192),
    ):
        opened = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel)
        solid = cv2.morphologyEx(opened, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(solid, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if (min(x, y) <= 0 or x+w >= patch.shape[1] or y+h+unit > patch.shape[0]
                    or min(w, h) < 1.3 * unit or max(w, h) > 3.75 * unit or not .55 <= w/h <= 1.5):
                continue
            dx, dy = (x + .5*w) / unit - 4, (y + .56*h) / unit - 5
            fill = cv2.contourArea(contour) / (w*h)
            if abs(dx) > 1.75 or not -3.3 <= dy <= -.35 or fill < .48:
                continue
            light = value[y:y+h, x:x+w]
            upper = float(np.median(light[:h//2]))
            drop = upper - float(np.median(light[h//2:]))
            shade = upper - float(np.median(value[y+h:y+h+unit, x+w//4:x+3*w//4]))
            # The bright face must darken towards its base. Ignore flat
            # paving, small fence posts and shadows cast onto adjacent sand.
            if upper < 135 or drop < -3 or (drop < 28 and shade < 30):
                continue
            tone = hue[y:y+h, x:x+w]
            # Cropping a standing actor at a brightness threshold can
            # manufacture a raised canopy. A blossom has a distinct core.
            if np.median(tone) <= 22 and np.ptp(tone[h//4:3*h//4, w//4:3*w//4]) < 5:
                continue
            score = .75 + min(.13, fill * .15) + min(.09, max(drop, shade) / 1200)
            if best is None or score > best.confidence:
                best = _Canopy((left+x, top+y, w, h), "fruit", score)
    return best


def _canopy(image: Frame, foot: tuple[float, float], unit: int) -> _Canopy | None:
    left, top = round(foot[0] - 2.5 * unit), round(foot[1] - 5 * unit)
    if min(left, top) < 0 or top + 7 * unit > image.shape[0] or left + 5 * unit > image.shape[1]:
        return None
    patch = image[top:top + 7 * unit, left:left + 5 * unit]
    best = None
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    for family, mask in enumerate(_silhouettes(patch)):
        closed = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if x == 0 or x + w == patch.shape[1] or y == 0 or y + h == patch.shape[0]:
                continue
            cx, cy = (x + w / 2) / unit - 2.5, (y + h / 2) / unit - 5
            # 补检没有独立的树冠证据。与脚底齐平的暖色物体也可能是站立的 NPC。
            if abs(cx) > 1.1 or not -3.8 <= cy <= -.4 or not .4 <= w / h <= 1.8:
                continue
            area = cv2.contourArea(contour)
            fill = area / (w * h)
            if not .38 <= area / unit**2 <= 12 or min(w, h) < .6 * unit or fill < .4:
                continue
            values = patch[y:y+h, x:x+w].max(axis=2)
            inside = mask[y:y+h, x:x+w]
            # A post crossing a bright fence rail fills the lower half but
            # pinches to a narrow stem above it. Fruit crowns have shoulders.
            if family in (1, 2, 3) and inside[h//6:h//2].mean() < .55:
                continue
            light = values[inside]
            if light.size < area * .45 or light.std() < 9:
                continue
            # 曲面冠顶受光，底部较暗，排除平整屋顶、铺装和草坪。
            upper = values[:h//2][inside[:h//2]]
            lower = values[h//2:][inside[h//2:]]
            if not upper.size or not lower.size or upper.mean() - lower.mean() < 12:
                continue
            score = .55 + min(.18, fill * .24) + min(.16, float(light.std()) / 160) + min(.08, area / unit**2 / 30)
            if not best or score > best.confidence:
                best = _Canopy((left+x, top+y, w, h), "plain" if family in (0, 4) else "fruit", score)
    return best


def _shaded_crown(image: Frame, foot: tuple[float, float], unit: int) -> _Canopy | None:
    """Inspect a missed trunk at native scale. Test the core at several sizes."""
    left, top = round(foot[0]) - 4 * unit, round(foot[1]) - 5 * unit
    if left < 0 or top < 0:
        return None
    patch = image[top:top + 7 * unit, left:left + 8 * unit]
    if patch.shape[:2] != (7 * unit, 8 * unit):
        return None
    hue, sat, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    colors: dict[TreeSpecies, MaskBool] = {
        "plain": (hue >= 53) & (hue < 85) & (sat >= 108) & (value >= 112),
        "fruit": (hue >= 29) & (hue <= 43) & (sat >= 160) & (value >= 120),
    }
    for species, mask in colors.items():
        centers = []
        for radius in (.38, .5, .57):
            size = 2 * round(unit * radius) + 1
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
            core = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel)
            _, _, stats, _ = cv2.connectedComponentsWithStats(core)
            for x, y, w, h, area in stats[1:]:
                if (not 1.4 * unit <= min(w, h) <= max(w, h) <= 3.2 * unit or not .67 <= w/h <= 1.32
                        or area < .58*w*h or abs(x + w/2 - 4*unit) > unit
                        or not 2*unit < y + h/2 < 4.65*unit or y+h+unit > patch.shape[0]):
                    continue
                face = value[y:y+h, x:x+w]
                top_light = float(np.median(face[:h//2]))
                shadow = np.median(value[y+h:y+h+unit, x+w//4:x+3*w//4])
                if top_light < 150 or top_light - shadow < 48 or top_light - np.median(face[h//2:]) < 7:
                    continue
                candidate = _Canopy((left+x, top+y, w, h), species, .84)
                if any(math.dist(candidate.center, c.center) < .4 * unit for c in centers):
                    return candidate
                centers.append(candidate)
                break
    return None


def _associate(
    trees: list[TreeObject], feet: list[tuple[float, float]], unit: int,
) -> dict[int, int]:
    # 透视会使冠顶偏离碰撞中心。优先选择双向最近且无歧义的配对，避免串到隔壁树。
    def nearest(options: list[tuple[float, int]]) -> int | None:
        options.sort()
        if len(options) > 1 and options[1][0] - options[0][0] < .4:
            return None
        return options[0][1]

    by_crown: dict[int, list[tuple[float, int]]] = {}
    by_trunk: dict[int, list[tuple[float, int]]] = {}
    for i, tree in enumerate(trees):
        if tree.removed:
            continue
        for j, (x, y) in enumerate(feet):
            dx, dy = (x - tree.x) / unit, (y - tree.y) / unit
            if abs(dx) <= 2.5 and -.65 <= dy <= 4:
                distance = math.hypot(dx, dy - 1.6)
                by_crown.setdefault(i, []).append((distance, j))
                by_trunk.setdefault(j, []).append((distance, i))
    matches = {}
    for i, options in by_crown.items():
        j = nearest(options)
        if j is not None and nearest(by_trunk[j]) == i:
            matches[j] = i
    return matches


def _same_scan_pines(
    result: MapObjectResult, trees: list[TreeObject], feet: list[tuple[float, float]], image: Frame, unit: int,
) -> int:
    """Build a local lighting reference from independent, grounded pines."""
    r = round(1.65 * unit)
    mono = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    samples = []
    for tree in trees:
        if tree.species != "plain" or not tree.trunk or tree.confidence < .85 or tree.removed:
            continue
        x, y = round(tree.x), round(tree.y)
        patch = mono[y-r:y+r, x-r:x+r]
        if patch.shape == (2*r, 2*r) and patch.std() >= 20:
            samples.append(patch)
    if len(samples) < 8:
        return 0
    template = np.median(samples, axis=0).astype(np.uint8)
    if template.std() < 20:
        return 0
    scores = cv2.matchTemplate(mono, template, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.nonzero((scores >= .955) & (scores == cv2.dilate(scores, np.ones((unit, unit), np.uint8))))
    count = 0
    for top, left in zip(ys, xs):
        x, y = int(left)+r, int(top)+r
        if any(math.hypot(x-t.x, y-t.y) < 2*unit for t in trees):
            continue
        if any(bx <= x < bx+w and by <= y < by+h for bx, by, w, h in (b.bbox for b in result.buildings)):
            continue
        roi = image[y-r:y+r, x-r:x+r]
        hue, sat, value = cv2.split(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV))
        if not _pine_tip(hue, sat, value, r):
            continue
        score = float(scores[top, left])
        nearby = [p for p in feet if abs(p[0]-x) <= 2*unit and -.5*unit <= p[1]-y <= 3*unit]
        if len(nearby) > 1 or (not nearby and score < .97):
            continue
        foot = nearby[0] if nearby else None
        if foot and any(math.dist(foot, t.trunk_xy) < 1.6*unit for t in trees):
            continue
        trees.append(TreeObject(
            id=f"local_pine_{count:04d}", x=x, y=y, approach_x=x, approach_y=y,
            species="plain", has_fruit_now=False, confidence=min(.94, score), dot_score=0.,
            bbox=(x-r, y-r, 2*r, 2*r), detector="local_pine", trunk=foot,
        ))
        count += 1
    return count


def _pine_tip(hue: Frame, sat: Frame, value: Frame, r: int) -> bool:
    tip = float(np.median(hue[:r, r//2:r+r//2]))
    return bool(46 <= tip <= 85 and np.median(sat) >= 80 and value.std() >= 20
                and value[:r].mean() - value[r:].mean() >= 18)


def _overlapping_foliage(species: TreeSpecies, reference: Frame, match: Frame) -> bool:
    """Compare the canopy silhouette, independent of a neighbouring tree's cast shadow.

    Only used for raw views that must agree with a second camera position.
    A saturated tile, wall or rail alone has neither a textured centre nor a
    compact foliage mask in both images.
    """
    if cv2.matchTemplate(match, reference, cv2.TM_CCOEFF_NORMED)[0, 0] < .74:
        return False
    margin = reference.shape[0] // 4
    core = np.s_[margin:-margin, margin:-margin]

    def silhouette(pixels: Frame) -> MaskBool | None:
        hue, sat, value = cv2.split(cv2.cvtColor(pixels, cv2.COLOR_BGR2HSV))
        if value.std() < 25 or value[core].std() < 12:
            return None
        if species == "plain":
            mask = (hue >= 43) & (hue <= 85) & (sat >= 95)
        else:
            mask = (hue >= 26) & (hue <= 44) & (sat >= 110)
        if not .20 <= mask.mean() <= .88 or mask[core].mean() < .55:
            return None
        return mask

    old, new = silhouette(reference), silhouette(match)
    return bool(old is not None and new is not None and (old & new).sum() >= .55 * (old | new).sum())


def _repeat_crown(
    tree: TreeObject, previous: Frame, current: Frame, unit: int, *, independent: bool = False,
    expected: tuple[int, int] | None = None, confirmed: bool = False,
) -> TreeObject | None:
    """Local shape under changed lighting, with an independent colour test."""
    x, y = round(tree.x), round(tree.y)
    r = round(1.65 * unit)
    grounded = tree.trunk is not None and tree.species == "plain"
    search = round((1.65 if grounded else 1.25) * unit)
    pad = r + search
    cx, cy = expected or (x, y)
    if (x < r or y < r or x + r > previous.shape[1] or y + r > previous.shape[0]
            or cx < pad or cy < pad or cx + pad > current.shape[1] or cy + pad > current.shape[0]):
        return None
    template = cv2.cvtColor(previous[y-r:y+r, x-r:x+r], cv2.COLOR_BGR2GRAY)
    if template.std() < 16:
        return None
    patch = current[cy-pad:cy+pad, cx-pad:cx+pad]
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
    _, confidence, _, (i, j) = cv2.minMaxLoc(scores)
    dx, dy = i - search, j - search
    if math.hypot(dx, dy) > search:
        return None
    match = patch[j:j+2*r, i:i+2*r]
    foliage = (independent and confidence >= .76 and math.hypot(dx, dy) <= unit
               and _overlapping_foliage(tree.species, previous[y-r:y+r, x-r:x+r], match))
    if not foliage and confidence < .90:
        # At dusk the cast shadow can dominate the outer ring. Require an
        # independent trunk, colour agreement and a strong inner crown.
        if not grounded or confidence < .72:
            return None
        margin = r // 2
        core = np.s_[margin:, margin:-margin]
        center = cv2.matchTemplate(gray[j:j+2*r, i:i+2*r][core], template[core], cv2.TM_CCOEFF_NORMED)
        if template[core].std() < 15 or float(center[0, 0]) < .89:
            return None
        color = cv2.matchTemplate(match, previous[y-r:y+r, x-r:x+r], cv2.TM_CCOEFF_NORMED)
        if float(color[0, 0]) < .76:
            return None
        confidence = min(.89, float(center[0, 0]))
    hue, sat, value = cv2.split(cv2.cvtColor(match, cv2.COLOR_BGR2HSV))
    tip = float(np.median(hue[:r, r//2:r+r//2]))
    if value.std() < 20 or np.median(sat) < 80:
        return None
    # A human confirmed the tree on the old map, not its continued existence.
    # Keep it only if texture and colour still agree at the projected location.
    repeat = foliage or (confirmed and confidence >= .94 and math.hypot(dx, dy) <= unit
              and cv2.matchTemplate(match, previous[y-r:y+r, x-r:x+r], cv2.TM_CCOEFF_NORMED)[0, 0] >= .90)
    if not repeat and tree.species == "plain":
        # A cliff cuts off the lower shadow. The weaker light gradient is
        # usable only when two different views agree on the crown.
        edge_pine = (independent and confidence >= .91 and 50 <= tip <= 85 and np.median(sat) >= 120
                     and value[:r].mean() - value[r:].mean() >= 14)
        if not edge_pine and not _pine_tip(hue, sat, value, r):
            return None
    elif not repeat and (not 22 <= tip <= 44 or np.median(sat) < 135):
        # A pale pink fruit crown stays bright and warm under blue light.
        # Retain a known fruit ID only with a matching prior and a shaded rim.
        warm = (hue <= 21) & (sat >= 48) & (value >= 158)
        if not (confidence >= .93 and 5 <= tip <= 21 and np.median(sat) >= 90
                and warm.mean() >= .18 and value.std() >= 32
                and cv2.matchTemplate(match, previous[y-r:y+r, x-r:x+r], cv2.TM_CCOEFF_NORMED)[0, 0] >= .84):
            return None
    left, top, width, height = tree.bbox
    dx, dy = dx + cx - x, dy + cy - y
    return replace(tree, x=tree.x+dx, y=tree.y+dy, bbox=(left+dx, top+dy, width, height),
                   confidence=min(.94, confidence), detector="registered_crown", has_fruit_now=False,
                   dot_score=0., trunk=None)


def _overlap_crown(
    tree: TreeObject, previous: Frame, views: ScanViews, alignment: ScanAlignment, unit: int,
    expected: tuple[int, int], confirmed: bool,
) -> TreeObject | None:
    x, y = round(tree.x), round(tree.y)
    pad = round(1.65 * unit) * 2
    if not (pad <= x <= previous.shape[1]-pad and pad <= y <= previous.shape[0]-pad):
        return None
    ref = previous[y-pad:y+pad, x-pad:x+pad]
    center = replace(tree, x=float(pad), y=float(pad))
    hits: list[TreeObject] = []
    cx, cy = expected
    for patch in views.patches(alignment, cx, cy, pad):
        hit = _repeat_crown(center, ref, patch, unit, independent=True, confirmed=confirmed)
        if hit is None:
            continue
        for prior in hits:
            if math.hypot(prior.x-hit.x, prior.y-hit.y) <= .65 * unit:
                dx, dy = (hit.x+prior.x)/2-pad+cx-x, (hit.y+prior.y)/2-pad+cy-y
                left, top, width, height = tree.bbox
                return replace(hit, x=tree.x+dx, y=tree.y+dy, bbox=(round(left+dx), round(top+dy), width, height),
                               confidence=min(hit.confidence, prior.confidence), detector="overlap_crown")
        hits.append(hit)
    return None


def recheck_registered_trees(
    old: MapObjectResult, result: MapObjectResult, previous: Frame, image: Frame,
    world: GameCacheWorld, unit: int, *, views: ScanViews | None = None, alignment: ScanAlignment | None = None,
    projected: MapObjectResult | None = None, marks: dict[str, str] | None = None,
) -> MapObjectResult:
    """Only registered images of the same island and geometry supply templates."""
    if previous.shape != image.shape or unit < 4:
        return result
    trees = list(result.trees)
    feet = [(x * unit, y * unit) for x, y in trunk_candidates(world)]
    positions = {t.id: t for t in (projected or old).trees}
    for tree in old.trees:
        target = positions.get(tree.id)
        label = (marks or {}).get(tree.id)
        if tree.removed or target is None or label == "ignore":
            continue
        if any(math.hypot(target.x-t.x, target.y-t.y) < 2*unit for t in trees):
            continue
        expected = round(target.x), round(target.y)
        confirmed = label in ("plain", "fruit")
        candidate = _repeat_crown(tree, previous, image, unit, expected=expected, confirmed=confirmed)
        if candidate is None and views is not None and alignment is not None:
            candidate = _overlap_crown(tree, previous, views, alignment, unit, expected, confirmed)
        if candidate is None:
            continue
        x, y = candidate.x, candidate.y
        if any(bx <= x < bx+w and by <= y < by+h for bx, by, w, h in (b.bbox for b in result.buildings)):
            continue
        trunk = None
        if tree.trunk is not None:
            nearby = [p for p in feet if math.dist(p, tree.trunk) < .8*unit]
            if len(nearby) != 1:
                continue
            trunk = nearby[0]
        if any(math.hypot(x-t.x, y-t.y) < 2*unit or
               (trunk and math.dist(trunk, t.trunk_xy) < 1.6*unit) for t in trees):
            continue
        trees.append(replace(candidate, trunk=trunk))
    return replace(result, trees=trees, meta={
        **result.meta, "profile_recovered": len(trees) - len(result.trees),
        "multi_view_recovered": sum(t.detector == "overlap_crown" for t in trees[len(result.trees):]),
        "plain_count": sum(t.species == "plain" for t in trees),
        "fruit_count": sum(t.species == "fruit" for t in trees),
    })


def _cliff_shadow(tree: TreeObject, image: Frame, unit: int) -> bool:
    if tree.species != "plain" or tree.trunk is not None:
        return False
    x, y, r = round(tree.x), round(tree.y), round(1.5*unit)
    if min(x, y) < r or x+r > image.shape[1] or y+r > image.shape[0]:
        return False
    patch = image[y-r:y+r, x-r:x+r]
    value = patch.max(axis=2)
    # A dark vertical cut through almost flat grass lacks both a bright
    # crown and a light-to-shadow transition. Grounded trees never use this.
    return bool(value[:r].mean()-value[r:].mean() < 14 and np.percentile(value, 95) < 180
                and value.std() > 18)


def confirm_scan_trees(
    result: MapObjectResult, image: Frame, world: GameCacheWorld, cell_px: int,
) -> MapObjectResult:
    """双通行面只在配准成功后参与复核。边缘、遮挡或缓存缺层时保留已有的视觉证据。"""
    if (not getattr(world, "clearance_polygons", ()) or cell_px < 4 or
            image.shape[:2] != (world.grid.height * cell_px, world.grid.width * cell_px)):
        return result
    feet = [(x * cell_px, y * cell_px) for x, y in trunk_candidates(world)]
    trees = list(result.trees)
    matches = _associate(trees, feet, cell_px)
    added = shaded = 0
    for j, point in enumerate(feet):
        if j in matches:
            i = matches[j]
            tree = trees[i]
            trees[i] = replace(tree, trunk=point, confidence=min(.99, tree.confidence + .03))
            continue
        crown = _canopy(image, point, cell_px)
        if not crown or crown.confidence < .82:
            crown = _lit_crown(image, point, cell_px)
        rechecked = not crown or crown.confidence < .82
        if rechecked:
            crown = _shaded_crown(image, point, cell_px)
        if crown is None:
            continue
        x, y = crown.center
        if any(math.hypot(x-t.x, y-t.y) < 2 * cell_px or math.dist(point, t.trunk_xy) < 1.6 * cell_px
               for t in trees):
            continue
        if any(bx <= x < bx + w and by <= y < by + h for bx, by, w, h in (b.bbox for b in result.buildings)):
            continue
        trees.append(TreeObject(
            id=f"anchor_{j:04d}", x=x, y=y, approach_x=point[0], approach_y=point[1],
            species=crown.species, has_fruit_now=False, confidence=crown.confidence, dot_score=0.,
            bbox=crown.box, detector="nvdb_canopy", trunk=point,
        ))
        added += 1
        shaded += int(rechecked)
    trees = [tree for tree in trees if not _cliff_shadow(tree, image, cell_px)]
    local = _same_scan_pines(result, trees, feet, image, cell_px)
    return replace(result, trees=trees, meta={
        **result.meta, "trunk_candidates": len(feet), "trunk_matches": len(matches), "trunk_recovered": added,
        "shaded_recovered": shaded, "local_pines": local,
        "plain_count": sum(t.species == "plain" for t in trees),
        "fruit_count": sum(t.species == "fruit" for t in trees),
    })
