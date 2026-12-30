"""Geometry and cross-frame checks for the max-zoom M-map avatar."""
import math

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._zoom_marker import read_zoom_marker

PLATE = (620, 190, 40, 20)


@pytest.mark.parametrize("heading", range(0, 360, 30))
@pytest.mark.parametrize("separation", [0, 2, 20])
def test_direction_scatter_at_one_center_does_not_imply_two_people(monkeypatch, heading, separation):
    from maapetit.agent.navigation import _zoom_marker as markers

    # Across masks a single blurred tip can change angle without changing body.
    # Two spatially separated hypotheses must still veto the whole reading.
    votes = iter([((48. + (i % 2) * separation, 29.), math.radians(heading + angle))
                  for i, angle in enumerate((-19., -18., -17., 18., 17.))])
    monkeypatch.setattr(markers, "_pointer", lambda *a, **kw: next(votes))
    if separation <= 2:
        assert markers.measure_pointer(_view(heading), PLATE, 1.) is None
    else:
        with pytest.raises(markers.ConflictingPointers):
            markers.measure_pointer(_view(heading), PLATE, 1.)


def _view(angle: float, *, hs: float = 1.0, orbit: float | None = None):
    frame = np.full((720, 1280, 3), (27, 136, 192), np.uint8)
    radius = math.radians(angle if orbit is None else orbit)
    facing = math.radians(angle)
    center = (640 + 25 * hs * math.sin(radius), 232 - 25 * math.cos(radius))
    rotation = np.array([[math.cos(facing), math.sin(facing)], [-math.sin(facing), math.cos(facing)]])
    corners = np.array([[0, -10], [-14, 5], [14, 5]]) @ rotation * (hs, 1) + center
    cv2.fillConvexPoly(frame, np.round(corners).astype(np.int32), (40, 162, 250))
    return frame


@pytest.mark.parametrize("degrees", range(0, 360, 30))
@pytest.mark.parametrize("hs", [1., 0.76])
def test_avatar_orbit_and_wide_triangle_agree(degrees, hs):
    frame = _view(degrees, hs=hs)
    marker = read_zoom_marker(frame, PLATE, hs)
    assert marker is not None
    assert marker.feet == (640., 245.)
    assert abs(math.remainder(marker.heading - degrees, 360)) <= 9
    assert marker.confirmed_by(frame.copy(), hs)
    assert not marker.confirmed_by(_view(degrees + 90, hs=hs), hs)


def test_no_direction_from_nearby_ornament_or_competing_arrows():
    assert read_zoom_marker(_view(0), None, 1) is None
    assert read_zoom_marker(_view(0, orbit=180), PLATE, 1) is None
    two = np.maximum(_view(90), _view(270))
    assert read_zoom_marker(two, PLATE, 1) is None
    assert read_zoom_marker(_view(90), (580, 150, 120, 50), 1) is None
    marker = read_zoom_marker(_view(0), PLATE, 1)
    assert marker and not marker.confirmed_by(_view(28, orbit=0), 1)
