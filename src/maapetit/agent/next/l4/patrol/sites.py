"""Tree filtering and reachable stand selection for island logging."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from maapetit.agent.navigation.island_cache import IslandCacheStore, filter_target_trees, reviewed_trees
from maapetit.agent.navigation.terrain_cost import TERRAIN_TREE_TRUNK
from maapetit.agent.navigation.v2_contracts import CellId, NavPlanError, Passage, bearing_deg
from maapetit.agent.next.l4.island_route import IslandRouteMap


@dataclass(frozen=True, slots=True)
class Site:
    id: str
    x: float
    y: float
    stand: CellId | None
    heading: float
    category: str
    excluded: bool = False
    locked: bool = False

    def marker(self, island: IslandRouteMap) -> dict[str, Any]:
        return {
            "id": self.id, "x": self.x, "y": self.y, "category": self.category,
            "stand": island.point(self.stand) if self.stand is not None else None,
            "heading": round(self.heading, 2),
            "locked": self.locked, "state": "excluded" if self.excluded else "pending" if self.stand else "unreachable",
        }


class PatrolGround:
    """Single source of admissible standing cells for a specific map snapshot."""

    def __init__(
        self, island: IslandRouteMap, blocked: frozenset[CellId],
        reachable: frozenset[CellId], returning: frozenset[CellId],
    ) -> None:
        self.island = island
        self._reachable = reachable
        self._returning = returning
        self.closed = blocked | island.policy.forbidden
        self.size = island.grid.metadata.spec.resolution_px

    def dry(self, col: int, row: int) -> CellId | None:
        cell = self.island.grid.find_cell_at(col, row)
        if cell is None or cell.id in self.closed or not cell.safe_anchor:
            return None
        if cell.passage is Passage.BANK:
            return None
        return cell.id

    def approach(self, x: float, y: float, preferred: tuple[float, float]) -> CellId | None:
        """Reject the trunk itself and any position separated by water, a wall or a step."""
        res = self.size
        col, row = math.floor(x / res), math.floor(y / res)
        tree = self.island.grid.find_cell_at(col, row)
        if tree and tree.id in self.closed:
            return None
        levels = self.island.terrain.terrain
        z = float(levels.height[row, col]) if levels is not None and self.island.terrain.in_bounds(col, row) else math.nan
        candidates: list[tuple[float, CellId]] = []
        meters = self.island.grid.metadata.spec.meters_per_cell
        radius = min(10, math.ceil(1.56 / meters))
        for r in range(row - radius, row + radius + 1):
            for c in range(col - radius, col + radius + 1):
                cell = self.dry(c, r)
                if cell is None or cell not in self._reachable or (c, r) == (col, row):
                    continue
                elevation = self.island.grid.cells[cell].elevation_m
                if math.isfinite(z) and (elevation is None or abs(elevation - z) > 0.4):
                    continue
                sx, sy = (c + 0.5) * res, (r + 0.5) * res
                distance = math.hypot(x - sx, y - sy) * meters / res
                if not 0.48 <= distance <= 1.56:
                    continue
                if not self._clear_to_tree(cell, col, row):
                    continue
                # Prefer the south approach to keep the trunk above the avatar in overhead view.
                cost = (abs(0.99 - distance) + 0.1 * math.hypot(sx - preferred[0], sy - preferred[1]) / res
                        + (0.4 if sy < y else 0) + 0.2 * self.island.grid.cells[cell].cost_weight)
                candidates.append((cost, cell))
        return min(candidates, key=lambda p: (p[1] not in self._returning, p[0]))[1] if candidates else None

    def _clear_to_tree(self, stand: CellId, x: int, y: int) -> bool:
        steps = max(abs(stand.col - x), abs(stand.row - y)) * 2
        for n in range(1, steps):
            c = round(stand.col + (x - stand.col) * n / steps)
            r = round(stand.row + (y - stand.row) * n / steps)
            if (c, r) == (x, y):
                continue
            # Only the trunk end of the sightline may cross its own footprint.
            # Never use this exception for walking, cliffs, water, or a second tree.
            if (max(abs(c - x), abs(r - y)) <= 1
                    and self.island.terrain.terrain_code[r, c] == TERRAIN_TREE_TRUNK):
                continue
            if self.dry(c, r) != CellId(c, r, stand.layer):
                return False
        return True


def validate_rect(raw: Any, island: IslandRouteMap) -> tuple[float, float, float, float]:
    limits = island.terrain
    if raw is None:
        return 0, 0, limits.pano_w, limits.pano_h
    if not isinstance(raw, list) or len(raw) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in raw):
        raise NavPlanError("InvalidRoute")
    x, y, w, h = (float(v) for v in raw if isinstance(v, (int, float)))
    if not (0 <= x < x + w <= limits.pano_w and 0 <= y < y + h <= limits.pano_h):
        raise NavPlanError("InvalidRoute")
    return x, y, x + w, y + h


def tree_sites(store: IslandCacheStore, ground: PatrolGround, command: dict[str, Any]) -> list[Site]:
    island = ground.island
    cid = island.grid.metadata.map_id
    left, top, right, bottom = validate_rect(command.get("area"), island)
    mode = {"all": "all_chop", "plain": "plain_only", "fruit": "fruit_only"}.get(command["species"])
    if not mode:
        raise NavPlanError("InvalidRoute")
    objects = store.load_objects(cid)
    if not objects or not objects.trees:
        return []
    overrides = store.load_overrides(cid)
    eligible = {t.id for t in filter_target_trees(objects.trees, mode=mode, overrides=overrides)}
    excluded = set(command["excluded"])
    sites = []
    seen: set[str] = set()
    for tree in reviewed_trees(objects.trees, overrides):
        if tree.removed or not (left <= tree.x < right and top <= tree.y < bottom):
            continue
        if command["species"] not in ("all", tree.species):
            continue
        if not tree.id or tree.id in seen:
            raise NavPlanError("InvalidRoute")
        seen.add(tree.id)
        tx, ty = tree.trunk_xy
        locked = tree.id not in eligible or any(
            x <= px < x + w and y <= py < y + h
            for x, y, w, h in overrides["nav_blocks"] for px, py in ((tree.x, tree.y), (tx, ty))
        )
        skip = locked or tree.id in excluded
        stand = None if skip else ground.approach(tx, ty, (tree.approach_x, tree.approach_y))
        heading = 0.0
        if stand:
            xy = island.point(stand)
            heading = bearing_deg(xy["x"], xy["y"], tx, ty)
        sites.append(Site(tree.id, tree.x, tree.y, stand, heading, tree.species, excluded=skip, locked=locked))
    return sites
