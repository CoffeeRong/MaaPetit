"""Check the full motion disc for live and preview starts without loading action workflows."""
from __future__ import annotations

from collections.abc import Iterator
import math

from maapetit.agent.navigation.jump_edges import WALK_STEP_TOL
from maapetit.agent.navigation.v2_contracts import CellId, GridPoint, NavGridSnapshot, PositionFix, Surface

# Grid squares are closed for safety checks. Include exact tangencies
# even when a subcell coordinate rounds just outside an edge.
CELL_EPS = 1e-9


def footprint(grid: NavGridSnapshot, fix: PositionFix, travel_m: float) -> Iterator[CellId]:
    """Include every grid square touching the possible motion disc, even at a corner."""
    x, y = fix.point.col, fix.point.row
    radius = fix.error_cells + travel_m / grid.metadata.spec.meters_per_cell + CELL_EPS
    for row in range(math.ceil(y-radius-.5), math.floor(y+radius+.5)+1):
        dy = max(0., abs(row-y)-.5)
        for col in range(math.ceil(x-radius-.5), math.floor(x+radius+.5)+1):
            dx = max(0., abs(col-x)-.5)
            if math.hypot(dx, dy) <= radius:
                yield CellId(col, row, fix.layer or 0)


def can_face(
    grid: NavGridSnapshot, fix: PositionFix, blocked: frozenset[CellId], *,
    blocked_steps: frozenset[tuple[CellId, CellId]] = frozenset(),
) -> bool:
    """A short turn may touch one confirmed tread, never an unlinked lip."""
    if fix.layer is None:
        return False
    center = grid.metadata.spec.clamp_cell(fix.point.col, fix.point.row, fix.layer)
    node = grid.get(center)
    if not node or (not node.safe_anchor and (node.surface is not Surface.SUPPORTED_EDGE or fix.score < .7)):
        return False
    dry = False
    tread = False
    clear = True
    for cell in footprint(grid, fix, .18):
        neighbor = grid.get(cell)
        if neighbor is None:
            # The observation itself must still be on one floor. Only the
            # extra reach of the 60 ms pulse may extend onto an adjacent step.
            distance = math.hypot(max(0., abs(fix.point.col-cell.col)-.5),
                                  max(0., abs(fix.point.row-cell.row)-.5))
            if (tread or not fix.reliable or fix.elevation_m is None or not math.isfinite(fix.elevation_m)
                    or distance <= fix.error_cells + CELL_EPS
                    or abs(center.col-cell.col) + abs(center.row-cell.row) != 1):
                return False
            neighbor = grid.find_cell_at(cell.col, cell.row)
            if neighbor is None or abs(neighbor.id.layer - center.layer) != 1:
                return False
            if node.elevation_m is None or abs(fix.elevation_m - node.elevation_m) > WALK_STEP_TOL:
                return False
            for a, b in ((center, neighbor.id), (neighbor.id, center)):
                if (a, b) in blocked_steps or not grid.has_stair(a, b):
                    return False
            tread = True
        if (cell in blocked or neighbor.id in blocked or neighbor.narrow or neighbor.surface is Surface.BLOCKED
                or not neighbor.dry_ground
                or (not node.safe_anchor and neighbor.surface is Surface.BUFFER)):
            return False
        if node.elevation_m is not None and (neighbor.elevation_m is None
                or not abs(neighbor.elevation_m - node.elevation_m) <= WALK_STEP_TOL):
            return False
        anchor = neighbor.safe_anchor
        clear &= anchor and neighbor.surface is Surface.CLEAR and neighbor.elevation_m is not None
        dry |= anchor
    return dry and (not tread or clear)


def preview_can_face(
    grid: NavGridSnapshot, origin: CellId, blocked: frozenset[CellId], *,
    blocked_steps: frozenset[tuple[CellId, CellId]] = frozenset(),
) -> bool:
    """Advisory only. Model a centered, quarter-cell fix without asserting an observed arrow."""
    node = grid.get(origin)
    if node is None:
        return False
    point = GridPoint(float(origin.col), float(origin.row))
    nominal = PositionFix(point, origin.layer, node.elevation_m, None, .25, 1., 0)
    return can_face(grid, nominal, blocked, blocked_steps=blocked_steps)
