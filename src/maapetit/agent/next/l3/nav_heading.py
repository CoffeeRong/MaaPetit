"""Confirm the camera basis independently of the avatar's initial facing."""
from __future__ import annotations

from collections.abc import Callable, Iterator
import math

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


def _can_face(grid: NavGridSnapshot, fix: PositionFix, blocked: frozenset[CellId]) -> bool:
    """A 60 ms alignment pulse can straddle a raster seam on the same dry terrace."""
    center = grid.metadata.spec.clamp_cell(fix.point.col, fix.point.row, fix.layer or 0)
    node = grid.get(center)
    if not node or (not node.safe_anchor and (node.surface is not Surface.SUPPORTED_EDGE or fix.score < .7)):
        return False
    dry = False
    for cell in _footprint(grid, fix, .18):
        neighbor = grid.get(cell)
        if (not neighbor or cell in blocked or neighbor.narrow or neighbor.surface is Surface.BLOCKED
                or neighbor.region & (Region.WATER | Region.OCEAN | Region.BRIDGE)
                or (not node.safe_anchor and neighbor.surface is Surface.BUFFER)):
            return False
        dry |= neighbor.safe_anchor
    return dry


def _can_probe(grid: NavGridSnapshot, fix: PositionFix, blocked: frozenset[CellId]) -> bool:
    """Without an arrow the longer probe can go in any direction."""
    for cell in _footprint(grid, fix, 2.4):
        node = grid.get(cell)
        if (not node or not node.safe_anchor or node.surface is not Surface.CLEAR
                or node.passage.cautious or cell in blocked):
            return False
    return True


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
    ) -> PositionFix:
        if not verify_contact and not start.reliable:
            # A coarse origin may seed the search, never a movement. With no
            # input in between, both measurements must describe the same place.
            stationary = observe()
            if (not stationary.reliable or stationary.layer != start.layer
                    or _distance(start.point, stationary.point) > start.error_cells + stationary.error_cells):
                raise NavPlanError("AnchorUnavailable")
            start = stationary
        if not _can_face(self._grid, start, blocked):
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
                or not (aligned.reliable or verify_contact) or not _can_face(self._grid, aligned, blocked)):
            raise NavPlanError("HeadingUnconfirmed")
        yaw = aligned.body_yaw_deg
        if yaw is not None and math.isfinite(yaw):
            source = "ForwardArrow"
        else:
            if not _can_probe(self._grid, aligned, blocked):
                raise NavPlanError("HeadingUnconfirmed")
            self._camera.face_forward(probe=True)
            after = observe()
            span = _distance(aligned.point, after.point)
            if (after.layer != aligned.layer or not after.reliable
                    or not 1.2 <= span <= 3.6 or span <= after.error_cells + aligned.error_cells + 1e-6
                    or not self._clear_trace(aligned, after, blocked)):
                raise NavPlanError("HeadingUnconfirmed")
            yaw = bearing_deg(aligned.point.col, aligned.point.row, after.point.col, after.point.row)
            aligned = after
            source = "ForwardMotion"
        self._camera.align_north(yaw)
        if self._writer:
            self._writer.write_heading(source, yaw)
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
