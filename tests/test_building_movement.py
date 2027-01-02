from contextlib import contextmanager
import json
from pathlib import Path
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
import pytest

from maapetit.agent.action import building_movement as building
from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps
from maapetit.agent.game_view import GameViewport
from maapetit.agent.img_types import OCRHit


def test_travel_contract():
    for action, value, valid in json.loads((Path(__file__).parent / "fixtures/movement_travel.json").read_text("utf8")):
        params = {"movements": [[action, value]]}
        if valid:
            assert parse_movement_steps(params) == ((action, value if action in ("neighbor_room", "neighbor_anchor") else 0),)
        else:
            with pytest.raises(ValueError):
                parse_movement_steps(params)


def hit(label, x=800, y=300):
    return OCRHit(label, (x, y, 60, 28))


@pytest.mark.parametrize(("direction", "label"), [("enter_building", "F 进入"), ("exit_building", "出门")])
def test_door_waits_for_world(direction, label):
    runtime = Mock(stopped=False)
    runtime.ocr.return_value = [hit(label)]
    runtime.ui.is_main_hud.side_effect = [True, True, False, True, False, True, True]
    assert run_movement_steps(runtime, ((direction, 0), ("left", 1)))
    runtime.press_key.assert_called_once_with("interact", post_delay=0.1)
    assert runtime.ui.is_main_hud.call_count == 7
    runtime.hold_key.assert_called_once_with("left", 1)


def test_wrong_prompt_and_timeout():
    runtime = Mock(stopped=False)
    runtime.ocr.return_value = [hit("离开房间")]
    assert not run_movement_steps(runtime, (("enter_building", 0),))
    runtime.press_key.assert_not_called()
    with patch("maapetit.agent.action.building_movement.monotonic", side_effect=[0, 1, 27]):
        assert not run_movement_steps(runtime, (("exit_building", 0), ("right", 1)))
    runtime.hold_key.assert_not_called()


def _page(color=160, selected=True):
    image = np.full((720, 1280, 3), (96, 128, 163), np.uint8)
    image[100:172, 35:110] = color
    if selected:
        image[123:149, 30:36] = (80, 210, 240)
    return image


@pytest.fixture
def phone(monkeypatch):
    monkeypatch.setattr(building, "_PORTRAITS", {})
    monkeypatch.setattr(building, "read_line_label", lambda _: "")
    runtime = Mock(stopped=False)
    runtime.ui.is_phone_open.side_effect = [False] + [True] * 8
    runtime.scroll_in_place.return_value = False
    runtime.ui.is_main_hud.side_effect = [False, True, True]
    runtime.capture.return_value = _page()
    return runtime


app = hit("米友家装", 131, 438)
title = hit("米友家装", 88, 12)
visit = hit("前往友邻家", 1125, 651)


@pytest.mark.parametrize("width,height", [(2560, 1080), (3440, 1440)])
def test_ultrawide_decor_uses_panel_coordinates_for_scroll_and_click(phone, width, height):
    viewport = GameViewport((width, height), 0, height)
    phone.frame_viewport = viewport
    raw = np.zeros((height, width, 3), np.uint8)
    band = round(height * 16 / 9)
    left = (width - band) // 2
    raw[:, left:left + band] = cv2.resize(_page(), (band, height))
    phone.capture.return_value = viewport.normalize(raw)
    names = [title, hit("绵朵莉", 88, 42)]
    phone.ocr.side_effect = [[], [app], names, names, [visit]]
    assert run_movement_steps(phone, (("neighbor_room", "绵朵莉"),))
    assert all(c.kwargs["anchor"] == "natural" for c in phone.ocr.call_args_list)
    assert viewport.to_capture(*phone.scroll.call_args.args) == pytest.approx(
        (left + 295 * height / 720, height / 2), abs=3,
    )
    expected = [(161, 422), (73, 136), visit.center]
    assert phone.click.call_count == len(expected)
    for click, (x, y) in zip(phone.click.call_args_list, expected, strict=True):
        assert viewport.to_capture(*click.args) == pytest.approx(
            (left + x * height / 720, y * height / 720), abs=4,
        )


@pytest.mark.parametrize("target", ["any", "绵朵莉"])
def test_phone_and_portrait_wheels_and_verify(target, phone):
    first, second = _page(180), _page(230)
    phone.capture.side_effect = [first, first, first, first, second, second, second, second, second]
    names = [title, hit("绵朵莉", 88, 42)]
    if target == "any":
        phone.ocr.side_effect = [[], [app], names, names, [visit]]
    else:
        other = [title, hit("云果", 88, 42)]
        phone.ocr.side_effect = [[], [app], other, other, names, names, [visit]]
    assert run_movement_steps(phone, (("neighbor_room", target),))
    phone.press_key.assert_called_once_with("phone", post_delay=0.8)
    points = [(295, 360)] if target == "any" else [(295, 360), (73, 360)]
    assert [c.args for c in phone.move.call_args_list] == points
    assert [c.args for c in phone.scroll.call_args_list] == points
    assert all(c.kwargs["dy"] < 0 for c in phone.scroll.call_args_list)
    phone.swipe.assert_not_called()
    assert phone.click.call_args_list[0] == call(161, 422, post_delay=1.0)
    assert phone.click.call_args_list[1] == call(73, 136, post_delay=0.45)
    assert phone.click.call_args == call(1155, 665, post_delay=0.1)


@pytest.mark.parametrize("wrong", [hit("确定", 1125, 651), hit("接取订单", 1125, 651),
                                   hit("前往友邻家", 360, 260), hit("传送", 1125, 651)])
def test_no_other_button_or_fallback(phone, wrong):
    name = [title, hit("云果", 88, 42)]
    phone.ocr.side_effect = [[app], name, name, [wrong]]
    assert not run_movement_steps(phone, (("neighbor_room", "云果"), ("left", 1)))
    assert phone.click.call_count == 2
    assert phone.press_key.call_args == call("menu", post_delay=0.5)
    phone.hold_key.assert_not_called()


def test_cached_portrait_only_prioritizes_a_row_and_reuses_each_signature():
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[260:340] = 150
    known = building._portrait(frame, 300)
    with (
        patch.dict(building._PORTRAITS, {"云果": known}),
        patch.object(building, "_portraits", return_value=[120, 300]),
        patch.object(building, "_portrait", wraps=building._portrait) as portrait,
    ):
        rows = building._ordered_portraits(frame, ("云果",), "幻雪")
    assert [y for y, _ in rows] == [300, 120]
    assert portrait.call_count == 2
    assert np.array_equal(rows[0][1], known)


def test_missing_resident_does_not_visit_another(phone):
    other = [title, hit("云果", 88, 42)]
    phone.ocr.side_effect = [[app], other, other, other, other]
    assert not run_movement_steps(phone, (("neighbor_room", "幻雪"),))
    assert phone.click.call_count == 2
    assert phone.scroll.call_count == 2


def test_no_app_after_scroll(phone):
    phone.capture.side_effect = [_page() + i * 5 for i in range(6)]
    phone.ocr.return_value = []
    assert not run_movement_steps(phone, (("neighbor_room", "any"),))
    assert phone.scroll.call_count == 5
    phone.click.assert_not_called()


def test_phone_list_stuck(phone):
    phone.ocr.return_value = []
    phone.scroll_in_place.return_value = True
    assert not building._open_decor(phone, lambda: False)
    assert phone.scroll_in_place.call_args_list == [call(295, 360, dy=-120, steps=2)] * 2
    phone.scroll.assert_not_called()
    phone.click.assert_not_called()


def test_unconfirmed_phone_never_scrolls(phone):
    phone.ui.is_phone_open.side_effect = None
    phone.ui.is_phone_open.return_value = False
    assert not building._open_decor(phone, lambda: False)
    phone.press_key.assert_called_once_with("phone", post_delay=0.8)
    phone.scroll_in_place.assert_not_called()
    phone.click.assert_not_called()


def test_phone_open_after_animation(phone):
    phone.ui.is_phone_open.side_effect = [False, False, True]
    phone.ocr.return_value = [app]
    assert building._open_decor(phone, lambda: False)
    phone.press_key.assert_called_once_with("phone", post_delay=0.8)
    phone.click.assert_called_once_with(161, 422, post_delay=1.0)


def test_stop_after_opening_phone(phone):
    phone.press_key.side_effect = lambda *args, **kwargs: setattr(phone, "stopped", True) or True
    assert not run_movement_steps(phone, (("neighbor_room", "any"),))
    phone.click.assert_not_called()
    phone.scroll.assert_not_called()


def test_unconfirmed_selection_blocks_travel(phone):
    phone.capture.return_value = _page(selected=False)
    name = [title, hit("云果", 88, 42)]
    phone.ocr.side_effect = [[app], name, name, name, name]
    assert not run_movement_steps(phone, (("neighbor_room", "云果"),))
    assert phone.click.call_count == 2


def _anchor_runtime():
    runtime = Mock(stopped=False)
    events = []

    @contextmanager
    def hold(keys):
        assert keys == ["backward"]
        events.append("S down")
        try:
            yield
        finally:
            events.append("S up")

    runtime.pressed_keys.side_effect = hold
    runtime.press_key.side_effect = lambda key, **kwargs: events.append(key) or True
    return runtime, events


@pytest.mark.parametrize(("saved", "ppd"), [(None, 1680 / 90), (8.25, 8.25)])
def test_anchor_waits_for_exit_then_turns(saved, ppd):
    runtime, events = _anchor_runtime()
    runtime.ocr.side_effect = [[], [hit("交谈")], [hit("F 出门")], [hit("出门")]]
    hud = iter([True, False, True, True])

    def world(frame):
        present = next(hud)
        events.append("hud" if present else "loading")
        return present

    runtime.ui.is_main_hud.side_effect = world
    route = parse_movement_steps({"movements": [["neighbor_anchor", "绵朵莉"], ["forward", "1"]]})
    with patch("maapetit.agent.action.movement_steps.travel_to_room", return_value=True) as travel, \
            patch("maapetit.agent.action.movement_steps._load_saved_yaw_px_per_deg", return_value=saved), \
            patch("maapetit.agent.action.movement_steps.turn_from_exit",
                  side_effect=lambda *args, **kw: events.append("turn") or True) as rotate:
        assert run_movement_steps(runtime, route)
    assert travel.call_args.args[1] == "绵朵莉"
    assert events == ["S down", "S up", "hud", "interact", "loading", "hud", "hud"] + ["turn"]
    assert rotate.call_args.args[2] == ppd
    runtime.hold_key.assert_called_once_with("forward", 1.0)


@pytest.mark.parametrize("failure", ["visit", "timeout", "cancel", "lost", "loading"])
def test_failed_anchor_does_not_turn_or_continue(failure):
    runtime, events = _anchor_runtime()
    runtime.ocr.side_effect = [[], [hit("出门")], [] if failure == "lost" else [hit("出门")]]
    times = [0, 11] if failure == "timeout" else [0, 1, 2, 30]

    def expired():
        return failure == "cancel" and "S down" in events

    with patch("maapetit.agent.action.movement_steps.travel_to_room", return_value=failure != "visit"), \
            patch.object(building, "monotonic", side_effect=times), \
            patch("maapetit.agent.action.movement_steps.turn_from_exit") as rotate:
        assert not run_movement_steps(runtime, (("neighbor_anchor", "any"), ("left", 1)), expired=expired)
    assert events == ([] if failure == "visit" else ["S down", "S up"] + (["interact"] if failure == "loading" else []))
    rotate.assert_not_called()
    runtime.hold_key.assert_not_called()


def test_exit_in_range_does_not_back_up():
    runtime, events = _anchor_runtime()
    runtime.ocr.return_value = [hit("F离开房间")]
    runtime.ui.is_main_hud.side_effect = [True, False, True, True]
    assert building.back_out_of_room(runtime, lambda: False)
    assert events == ["interact"]


def test_plain_visit_stays_inside():
    runtime, events = _anchor_runtime()
    with patch("maapetit.agent.action.movement_steps.travel_to_room", return_value=True):
        assert run_movement_steps(runtime, (("neighbor_room", "any"),))
    assert events == []


def test_unreadable_last_portrait_stops_after_two_unchanged_scrolls(phone):
    with (
        patch.object(building, "_open_decor", return_value=True),
        patch.object(building, "_panel_view", return_value=_page()),
        patch.object(building, "_heading", return_value=(True, "")),
        patch.object(building, "_ordered_portraits", return_value=[(136, _page())]),
        patch.object(building, "_scroll_down", return_value=True) as scroll,
    ):
        assert not building.travel_to_room(phone, "云果", lambda: False)
    phone.click.assert_called_once()
    assert scroll.call_count == 2


def test_accept_target_alias_and_stop_during_last_read(phone):
    phone.ocr.return_value = [title, hit("自定义")]
    assert building._heading(phone, _page(), ("自定义",)) == (True, "自定义")
    phone.ocr.return_value = [title]
    with patch.object(building, "_panel_view", return_value=_page()):
        assert building._select_portrait(phone, 136, lambda: phone.sleep.call_count >= 3, ()) is None
    assert phone.sleep.call_count == 3
    phone.log.assert_not_called()
