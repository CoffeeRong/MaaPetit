"""One identity across snow, bystanders, clamped panning and a zoom change."""
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation._scan_player import ScanPlayer
from maapetit.agent.navigation._scan_search import _OverviewCenter


def _snow():
    return np.full((720, 1280, 3), (232, 248, 254), np.uint8)


def _badge(frame, x, name="Maple", *, y=270, pointer=True, hs=1., score=.96):
    label = frame[y:y+20, x-20:x+20].copy()
    for thickness, color in ((4, (55, 55, 58)), (1, (248, 248, 248))):
        cv2.putText(label, "AB", (4, 16), cv2.FONT_HERSHEY_SIMPLEX, .56, color, thickness, cv2.LINE_AA)
    half = round(20 * hs)
    frame[y:y+20, x-half:x+half] = cv2.resize(label, (half*2, 20))
    if pointer:
        corners = np.array([[35, 0], [20, -14], [20, 14]]) * (hs, 1.) + (x, y+42)
        cv2.fillConvexPoly(frame, np.round(corners).astype(np.int32), (40, 162, 250))
    return SimpleNamespace(text=name, score=score, box=(x-half, y, half*2, 20))


def _read(player, frame, *hits, detail=False):
    return player.observe(frame, lambda **_: hits, detail=detail)


@pytest.mark.parametrize("hs", [1., .76])
def test_plate_on_snow_beats_nearby_label_and_cannot_switch_players(hs):
    player = ScanPlayer(None, "Forest", hs)
    frame = _snow()
    passerby = _badge(frame, 640, "Mabel", pointer=False, hs=hs)
    assert _read(player, frame, passerby) is None
    own = _badge(frame, 385, hs=hs)
    observed = _read(player, frame, passerby, own)
    assert observed and observed.foot_xy == (385., 312.) and player.name == "Maple"
    assert "Maple" not in player.status and "Mabel" not in player.status

    after = _snow()
    stranger = _badge(after, 640, "Mabel", hs=hs)
    assert _read(player, after, stranger) is None
    assert _read(player, after, stranger, detail=True) is None
    assert player.name == "Maple"


def test_edge_name_only_guides_and_two_pointers_cannot_establish_identity():
    player = ScanPlayer(None, None, 1.)
    frame = _snow()
    edge = _badge(frame, 65, "Birch", y=488, pointer=False)
    lead = _read(player, frame, edge)
    assert lead and lead.offscreen and not lead.found and lead.foot_xy is None
    assert lead.offscreen_dir_xy == (-1., 1.) and not player.name
    first, second = _badge(frame, 400), _badge(frame, 740, "Birch")
    assert _read(player, frame, edge, first, second) is None and not player.name
    found = _read(player, frame, edge, first)
    assert found and found.found and player.name == "Maple"
    assert _read(player, frame, edge) is None


def test_visual_recovery_requires_unique_local_pointer_in_same_zoom_and_session():
    player = ScanPlayer(None, None, 1.)
    frame = _snow()
    assert _read(player, frame, _badge(frame, 300))
    shifted = _snow()
    _badge(shifted, 650, pointer=False)
    assert _read(player, shifted) is None
    _badge(shifted, 650)
    recovered = _read(player, shifted)
    assert recovered and recovered.source == "template" and recovered.foot_xy == (650., 312.)
    assert _read(player, shifted, detail=True) is None
    assert _read(ScanPlayer("Maple", None, 1.), shifted) is None
    _badge(shifted, 420)
    assert _read(player, shifted) is None
    hud = _snow()
    _badge(hud, 54)
    assert _read(player, hud) is None


def test_single_glyph_requires_the_only_plate_and_a_pointer_without_overwriting_the_name():
    player = ScanPlayer("橡树", None, 1.)
    frame = _snow()
    half = _badge(frame, 610, "树", pointer=False)
    assert _read(player, frame, half, detail=True) is None
    half = _badge(frame, 610, "树")
    assert _read(player, frame, half) is None
    assert _read(player, frame, half, detail=True)
    stranger = _badge(frame, 800, "海棠", pointer=False)
    assert _read(player, frame, half, stranger, detail=True) is None
    assert _read(player, frame, _badge(frame, 610, "棠"), detail=True) is None
    assert player.name == "橡树"


@pytest.mark.parametrize("name, score", [("Forest", .97), ("地图", .97), ("Oak", .59)])
def test_stops_and_low_confidence_labels_do_not_seed_a_template(name, score):
    player = ScanPlayer(None, "Forest", 1.)
    frame = _snow()
    assert _read(player, frame, _badge(frame, 640, name, score=score)) is None
    assert not player.name


def test_sand_requires_a_pointer_and_repeated_full_identity_to_zoom_at_the_western_stop():
    # The usual orange mask merges with the sand. Only the pointer stands
    # out from its local background, and it is too dim for the red core.
    frame = np.full((720, 1280, 3), (107, 185, 211), np.uint8)
    hit = _badge(frame, 347, y=281, pointer=False)
    player = ScanPlayer(None, None, 1.)
    assert not _read(player, frame, hit)
    cv2.fillConvexPoly(frame, np.array([[369, 323], [357, 312], [357, 334]]), (30, 135, 197))
    observed = _read(player, frame, hit)
    assert observed and observed.foot_xy == (347., 323.) and observed.source == "arrow"
    point = observed.foot_xy
    center = _OverviewCenter(1.)
    assert center.drag(point, observed) and center.drag(point, observed)
    assert center.drag(point, observed) is None
    for invalid in (replace(observed, source="name_only"), replace(observed, discovered_name="Other"),
                    replace(observed, ambiguous=True), replace(observed, arrow_xy=(322., 323.)),
                    replace(observed, selected_plate=(1, 281, 40, 20))):
        check = _OverviewCenter(1.)
        assert check.drag(point, observed) and check.drag(point, observed)
        assert check.drag(point, invalid)


def test_clamped_axis_can_zoom_only_after_two_attempts_with_the_player_still_visible():
    center = _OverviewCenter(1.)
    assert center.drag((440., 316.))
    assert center.drag((441., 317.))
    assert center.drag((440., 314.)) is None
    # The map moved again. Prior stalls can no longer justify zooming.
    assert center.drag((485., 316.))
    assert center.drag((485., 316.))
    for _ in range(4):
        assert center.drag((145., 324.))
