"""Confirm the camera basis independently of the avatar's initial facing."""
from __future__ import annotations

from collections.abc import Callable, Iterator
import math

from maapetit.agent.navigation.jump_edges import WALK_STEP_TOL
from maapetit.agent.navigation.nav_events import NavEventWriter
from maapetit.agent.navigation.v2_contracts import (
    CellId, GridPoint, NavGridSnapshot, NavPlanError, PositionFix, Region, Surface,
    bearing_deg, wrap_180,
)
from maapetit.agent.next.l3.nav_executors import ReversibleCamera


# Grid squares are closed for safety checks. Include exact tangencies
# even when a subcell coordinate rounds just outside an edge.
_CELL_EPS = 1e-9


def _distance(a: GridPoint, b: GridPoint) -> float:
    return math.hypot(b.col - a.col, b.row - a.row)


def _footprint(grid: NavGridSnapshot, fix: PositionFix, travel_m: float) -> Iterator[CellId]:
    """Include every grid square touching the possible motion disc, even at a corner."""
    x, y = fix.point.col, fix.point.row
    radius = fix.error_cells + travel_m / grid.metadata.spec.meters_per_cell + _CELL_EPS
    for row in range(math.ceil(y-radius-.5), math.floor(y+radius+.5)+1):
        dy = max(0., abs(row-y)-.5)
        for col in range(math.ceil(x-radius-.5), math.floor(x+radius+.5)+1):
            dx = max(0., abs(col-x)-.5)
            if math.hypot(dx, dy) <= radius:
                yield CellId(col, row, fix.layer or 0)


def _can_face(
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
    for cell in _footprint(grid, fix, .18):
        neighbor = grid.get(cell)
        if neighbor is None:
            # The observation itself must still be on one floor. Only the
            # extra reach of the 60 ms pulse may extend onto an adjacent step.
            distance = math.hypot(max(0., abs(fix.point.col-cell.col)-.5),
                                  max(0., abs(fix.point.row-cell.row)-.5))
            if (tread or not fix.reliable or fix.elevation_m is None or not math.isfinite(fix.elevation_m)
                    or distance <= fix.error_cells + _CELL_EPS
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
                or neighbor.region & (Region.WATER | Region.OCEAN | Region.BRIDGE)
                or (not node.safe_anchor and neighbor.surface is Surface.BUFFER)):
            return False
        if node.elevation_m is not None and (neighbor.elevation_m is None
                or not abs(neighbor.elevation_m - node.elevation_m) <= WALK_STEP_TOL):
            return False
        clear &= neighbor.safe_anchor and neighbor.surface is Surface.CLEAR and neighbor.elevation_m is not None
        dry |= neighbor.safe_anchor
    return dry and (not tread or clear)


def _has_arrow(fix: PositionFix) -> bool:
    return fix.body_yaw_deg is not None and math.isfinite(fix.body_yaw_deg)


def _stationary_arrow(previous: PositionFix, fresh: PositionFix) -> PositionFix:
    """No input between frames. Only a new observation at the same position can resolve occlusion."""
    if not _has_arrow(fresh):
        raise NavPlanError("HeadingUnconfirmed")
    if (not fresh.reliable or fresh.captured_ms <= previous.captured_ms or fresh.layer != previous.layer
            or _distance(previous.point, fresh.point) > previous.error_cells + fresh.error_cells):
        raise NavPlanError("AnchorUnavailable")
    return fresh


class HeadingGuard:
    """Face north, then check both direction and progress on a short first leg."""

    def __init__(self, grid: NavGridSnapshot, camera: ReversibleCamera, writer: NavEventWriter | None):
        self._grid = grid
        self._camera = camera
        self._writer = writer
        self._needs_check = True
        self._corrections = 0
        self._lost = False

    @property
    def needs_check(self) -> bool:
        return self._needs_check

    def invalidate(self) -> None:
        """Contact breaks the displacement baseline, even after a good position fix."""
        self._needs_check = True
        self._lost = True

    def needs_reference(self, north_trusted: bool) -> bool:
        return self._lost or not north_trusted

    def reference(
        self, start: PositionFix, observe: Callable[[], PositionFix], blocked: frozenset[CellId],
        *, verify_contact: bool = False,
        blocked_steps: frozenset[tuple[CellId, CellId]] = frozenset(),
    ) -> PositionFix:
        # Share one stationary retry between the initial and post-turn readings.
        rechecked = not verify_contact and (not start.reliable or not _has_arrow(start))
        if rechecked:
            start = _stationary_arrow(start, observe())
        if not _has_arrow(start):
            raise NavPlanError("HeadingUnconfirmed")

        def can_face(fix: PositionFix) -> bool:
            return _can_face(self._grid, fix, blocked, blocked_steps=blocked_steps)

        if not can_face(start):
            raise NavPlanError("UnsafeEndpoint")
        # Only a forward pulse ties the avatar's arrow to the camera. The first
        # map observation alone cannot tell which way a strafe will move.
        self._camera.face_forward()
        aligned = observe()
        if verify_contact and (aligned.layer != start.layer or aligned.score < .62 or aligned.error_cells > .65
                               or _distance(start.point, aligned.point) > .25
                               or aligned.body_yaw_deg is None or not math.isfinite(aligned.body_yaw_deg)):
            raise NavPlanError("AnchorUnavailable")
        if (aligned.layer != start.layer or _distance(start.point, aligned.point) > 1.5
                or not (aligned.reliable or verify_contact) or not can_face(aligned)):
            raise NavPlanError("HeadingUnconfirmed")
        if not rechecked and not _has_arrow(aligned):
            aligned = _stationary_arrow(aligned, observe())
            if _distance(start.point, aligned.point) > 1.5 or not can_face(aligned):
                raise NavPlanError("HeadingUnconfirmed")
        yaw = aligned.body_yaw_deg
        if yaw is None or not math.isfinite(yaw):
            raise NavPlanError("HeadingUnconfirmed")
        self._camera.align_north(yaw)
        if self._writer:
            self._writer.write_heading("ForwardArrow", yaw)
        self._needs_check = True
        self._corrections = 0
        self._lost = False
        return aligned

    def _clear_trace(self, start: PositionFix, end: PositionFix, blocked: frozenset[CellId]) -> bool:
        """Clip the observed segment to each row, including squares touched at corners."""
        a, b = sorted((start.point, end.point), key=lambda p: p.row)
        dx, dy = b.col - a.col, b.row - a.row
        half = .5 + _CELL_EPS
        for row in range(math.ceil(a.row-half), math.floor(b.row+half)+1):
            lo = max(0., (row-half-a.row)/dy) if dy else 0.
            hi = min(1., (row+half-a.row)/dy) if dy else 1.
            left, right = sorted((a.col+dx*lo, a.col+dx*hi))
            for col in range(math.ceil(left-half), math.floor(right+half)+1):
                cid = CellId(col, row, start.layer or 0)
                cell = self._grid.get(cid)
                if (not cell or cid in blocked or not cell.safe_anchor
                        or cell.passage.cautious or cell.surface is not Surface.CLEAR):
                    return False
        return True

    def check(
        self, start: PositionFix, predicted: GridPoint, observed: PositionFix, camera_yaw: float,
        *, blocked: frozenset[CellId],
    ) -> bool:
        """Return whether the view was trimmed and another short leg is needed."""
        if start.layer != observed.layer:
            self._needs_check = True
            return False
        origin = start.point
        span = _distance(origin, predicted)
        if span < 2.0:
            return False
        actual = _distance(origin, observed.point)
        planned = bearing_deg(origin.col, origin.row, predicted.col, predicted.row)
        measured = bearing_deg(origin.col, origin.row, observed.point.col, observed.point.row)
        delta = wrap_180(measured - planned)
        if self._writer:
            self._writer.write_heading("Displacement", camera_yaw, delta=delta, expected=span, actual=actual)
        uncertainty = start.error_cells + observed.error_cells
        if actual <= uncertainty:
            raise NavPlanError("HeadingUnconfirmed")
        lateral = abs(math.sin(math.radians(delta))) * actual
        needs_trim = abs(delta) > 4.0 and lateral > max(.65, uncertainty)
        if abs(delta) > 25.0 or needs_trim:
            if not (start.reliable and observed.reliable and self._clear_trace(start, observed, blocked)):
                raise NavPlanError("HeadingMismatch")
        if abs(delta) > 25.0:
            # A short tap can leave the old body arrow in place. Only a
            # clean first displacement corroborated by a new arrow may
            # replace that estimate. Never infer yaw from sliding contact.
            arrow = observed.body_yaw_deg
            if (not self._needs_check or self._corrections or span > 4.75
                    or abs(delta) > 60 or lateral <= uncertainty or min(start.score, observed.score) < .8
                    or not .75 * span <= actual <= 1.6 * span or arrow is None or not math.isfinite(arrow)
                    or abs(wrap_180(arrow - measured)) > 12):
                raise NavPlanError("HeadingMismatch")
            self._camera.align_north(camera_yaw + delta)
            self._corrections = 1
            if self._writer:
                self._writer.write_heading("NorthRetry", camera_yaw + delta)
            return True
        if observed.score < 0.60 or not 0.45 * span <= actual <= 1.65 * span:
            raise NavPlanError("HeadingMismatch")
        # Avoid chasing sub-cell registration noise, especially on short moves.
        if needs_trim:
            if self._corrections >= 2:
                raise NavPlanError("HeadingMismatch")
            self._camera.align_north(camera_yaw + delta)
            self._corrections += 1
            self._needs_check = True
            return True
        self._needs_check = False
        self._corrections = 0
        return False
