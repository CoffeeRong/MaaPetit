"""One identity across snow, bystanders, clamped panning and a zoom change."""
from dataclasses import replace

import cv2
import numpy as np
import pytest

from maapetit.agent.action.island_workspace import handle
from maapetit.agent.navigation.island_cache import load_player_name, save_player_name
from maapetit.agent.navigation.map_nameplate import map_identity
from maapetit.agent.navigation._scan_player import ScanPlayer
from maapetit.agent.navigation._scan_search import _OverviewCenter
from tests._map_hud import badge as _badge


def _snow():
    return np.full((720, 1280, 3), (232, 248, 254), np.uint8)


def _read(player, frame, *hits, detail=False):
    return player.observe(frame, lambda **_: hits, detail=detail)


@pytest.mark.parametrize("hs", [1., .76])
@pytest.mark.parametrize("y", [100, 157, 185, 186, 187, 312, 313, 314, 315, 438, 439, 440])
def test_visual_recovery_has_bounded_scratch_and_checks_distant_duplicates(monkeypatch, hs, y):
    from maapetit.agent.navigation._scan_player import _recover

    frame = _snow()
    x, top, w, h = _badge(frame, 605, y=y, hs=hs).box
    crop = cv2.cvtColor(frame[top:top+h, x:x+w], cv2.COLOR_BGR2GRAY)
    match = cv2.matchTemplate

    def limited(image, template, method):
        result = match(image, template, method)
        assert result.nbytes <= 128 * 1280 * 4
        return result

    monkeypatch.setattr(cv2, "matchTemplate", limited)
    assert _recover(frame, crop, hs) == (x, y, w, h)
    _badge(frame, 865, y=425 if y < 220 else 112, hs=hs)
    assert _recover(frame, crop, hs) is None


@pytest.mark.parametrize("hs", [1., .76])
def test_covered_body_needs_repeated_full_name_and_cannot_learn_a_heading(hs):
    player = ScanPlayer("Maple", "Forest", hs)
    frame = _snow()
    plate = _badge(frame, 640, pointer=False, hs=hs)
    gold = (100, 170, 218)
    half = round(10 * hs)
    frame[302:322, 640-half:640+half] = gold
    assert not _read(player, frame, plate, detail=True)
    assert not _read(player, frame, plate)
    assert not _read(player, frame, plate)
    for _ in range(2):
        hit = _read(player, frame, plate, detail=True)
        assert hit and hit.source == "covered" and not hit.arrow_xy and hit.yaw_deg is None
    other = _badge(frame, 840, "Other", pointer=False, hs=hs)
    assert not _read(player, frame, plate, other, detail=True)
    assert not _read(player, frame, other, detail=True)
    frame[289:335, 600:680] = gold
    assert not _read(player, frame, plate, detail=True)


def test_manual_nameplate_wins_without_teaching_ocr_or_accepting_a_bystander(tmp_path):
    root = tmp_path / "islands"
    save_player_name("Oak", root)
    cal = {"self_player_name": "Mabel"}
    read = {"action": "nameplate"}
    assert handle(root, read) == {"name": ""}
    assert handle(root, dict(read, name=" Map_le ")) == {"name": "Maple"}
    for bad in (None, 12, "123", "x", "雪", "_?", "a" * 17):
        with pytest.raises(ValueError, match="InvalidNameplate"):
            handle(root, dict(read, name=bad))
    assert handle(root, read) == {"name": "Maple"}
    for planet in ("Forest", "MapleIsland"):
        player = ScanPlayer(*map_identity(root, cal, planet), 1.)
        frame = _snow()
        other = _badge(frame, 640, "Mabel")
        assert _read(player, frame, other) is None
        hit = _read(player, frame, other, _badge(frame, 720))
        assert hit and hit.discovered_name == "Maple"
    assert handle(root, dict(read, name="")) == {"name": ""}
    assert map_identity(root, cal, "Forest") == ("Mabel", "Forest")
    assert load_player_name(root) == "Oak"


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


def test_uncached_plate_only_guides_a_local_recheck_without_locking_identity():
    player = ScanPlayer(None, None, 1.)
    image = _snow()
    who = _badge(image, 380, pointer=False)
    assert _read(player, image, who) is None
    assert player.unverified_plate == ("Maple", who.box) and player.name is None
    other = _badge(image, 620, "Mabel", pointer=False)
    assert _read(player, image, who, other) is None
    assert player.unverified_plate is None and player.name is None
    assert _read(player, image, who, detail=True) is None
    assert player.unverified_plate is None and player.name is None
    known = ScanPlayer("Mabel", None, 1.)
    assert _read(known, image, who) is None and known.unverified_plate is None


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


@pytest.mark.parametrize("name,score,extra,accepted", [
    ("Maple", .97, False, True), ("Maple", .80, False, False),
    (None, .98, False, False), ("Maple", .98, True, True),
])
def test_only_repeated_unique_saved_name_can_guide_magnification(name, score, extra, accepted):
    player = ScanPlayer(name, None, 1.)
    frame = _snow()
    labels = [_badge(frame, 214, pointer=False, score=score)]
    if extra:
        labels.append(_badge(frame, 720, "Other", pointer=False))
    assert not _read(player, frame, *labels) and not player.paired_hint()
    assert not _read(player, frame, *labels)
    assert bool(player.paired_hint()) == accepted
    assert not _read(player, frame) and not player.paired_hint()


@pytest.mark.parametrize("hs", [.76, 1.])
@pytest.mark.parametrize("other,dx,guide", [
    ("Shop", 220, True), ("Shop", 60, False), ("MAPLE", 220, False), ("Maple", 60, False),
])
def test_only_local_competitors_or_duplicate_names_veto_a_lens_hint(hs, other, dx, guide):
    # OCR order, viewport offset and horizontal compression do not change who
    # could own a pointer. The first OCR score need not be the player's score.
    for x in (211, 640, 893):
        player = ScanPlayer("Maple", None, hs)
        frame = _snow()
        own = _badge(frame, x, pointer=False, hs=hs)
        label = _badge(frame, x + round(dx * hs), other, score=.78, pointer=False, hs=hs)
        for i, hits in enumerate(((label, own), (own, label))):
            assert _read(player, frame, *hits) is None
            assert bool(player.unverified_plate) == guide
            assert player.paired_hint() == ((float(x), 312.) if guide and i else None)
        assert _read(player, frame, label) is None
        assert player.paired_hint() is None


@pytest.mark.parametrize("other,dx", [("Maple", 220), ("Shop", 60), ("Oak", 0)])
def test_a_matching_template_never_wins_against_competing_ocr(other, dx):
    player = ScanPlayer("Maple", None, 1.)
    frame = _snow()
    own = _badge(frame, 420)
    assert _read(player, frame, own)
    # The second reading need not look identical to the saved template.
    other_hit = _badge(frame, 420 + dx, other, pointer=False)
    if dx:
        cv2.rectangle(frame, (403 + dx, 270), (418 + dx, 289), (70, 70, 70), -1)
    assert not _read(player, frame, other_hit)
    assert not player.paired_hint()


@pytest.mark.parametrize("other", [(40, 162, 250), (40, 162, 231)])
def test_a_second_geometric_arrow_is_not_an_occluded_player(other):
    player = ScanPlayer("Maple", None, 1.)
    frame = _snow()
    plate = _badge(frame, 640)
    cv2.fillConvexPoly(frame, np.array([[605, 312], [620, 298], [620, 326]]), other)
    for detail in (False, False, True):
        assert not _read(player, frame, plate, detail=detail)
        assert not player.paired_hint() and not player.unverified_plate


@pytest.mark.parametrize("detail", [True, False])
@pytest.mark.parametrize("name,dx", [("MAPLE", 221), ("Shop", 65)])
def test_unoutlined_competitor_can_veto_but_never_seed_identity(detail, name, dx):
    player = ScanPlayer("Maple", None, 1.)
    frame = _snow()
    own = _badge(frame, 420)
    faint = _badge(frame.copy(), 420 + dx, name, pointer=False)
    assert not _read(player, frame, own, faint, detail=detail)
    assert player.ambiguous and player.overview_tile() is None


@pytest.mark.parametrize("rival", ["arrow", "same_name", "close_box"])
def test_recovered_plate_does_not_sweep_past_a_conflict(rival):
    frame = _snow()
    x, y, w, h = _badge(frame, 640).box
    crop = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY)
    hits = []
    if rival == "arrow":
        cv2.fillConvexPoly(frame, np.array([[605, 312], [620, 298], [620, 326]]), (40, 162, 250))
    else:
        same = rival == "same_name"
        hits.append(_badge(frame.copy(), 920 if same else 696, "Maple" if same else "Oak", pointer=False))
    player = ScanPlayer("Maple", None, 1.)
    assert not _read(player, frame, *hits)
    assert player.revisit(frame, crop) is None
    assert player.ambiguous and not player.paired_hint()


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
