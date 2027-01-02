from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event, get_ident
from unittest.mock import MagicMock, Mock, patch

import numpy as np
import pytest

from maapetit.agent.action.glenn_food import selection
from maapetit.agent.glenn_food import (
    Cell,
    Dish,
    Selection,
    Unreadable,
    pending_read,
    read_price_row,
    servings,
    verified_prices,
)
from maapetit.agent.glenn_food_view import ShopView


def price_cell(x: int, y: int, price: int) -> Cell:
    return Cell(x, y, np.full((22, 27, 3), price, np.uint8))


@pytest.fixture
def target():
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch("maapetit.agent.glenn_food.worker_ocr"),
        patch("maapetit.agent.glenn_food.read_price_row", side_effect=lambda _, crops: [int(c[0, 0, 0]) for c in crops]),
    ):
        yield lambda prices: Selection(worker, Dish(0, "料理", 70, False, False, prices), set())


def test_picker_anchors_partial_last_page_by_quantity(target):
    # Two identical complete pages followed by a bottom-clamped overlap.
    row = [price_cell(i, 295, 31) for i in range(7)]
    last = [price_cell(0, 435, 29)]
    with (
        patch(
            "maapetit.agent.glenn_food.price_rows",
            side_effect=[
                [row, row],
                [row, row],
                [last],
            ],
        ),
        patch("maapetit.agent.glenn_food.picker_open", return_value=True),
        patch("maapetit.agent.glenn_food.price_coins", return_value=[(295, i) for i in range(14)]),
        patch("maapetit.agent.glenn_food.next_picker_page", return_value=MagicMock()),
    ):
        view = ShopView(
            Mock(capture_horizontal_scale=0.75, capture_vertical_scale=1),
            worker=Mock(), panel="picker",
        )
        assert servings(view, MagicMock(), target([31] * 28 + [29])) == [31] * 28 + [29]


def test_picker_rejects_wrong_sum_and_changed_order(target):
    cells = [price_cell(365, 294, 53), price_cell(456, 294, 31)]
    with (
        patch("maapetit.agent.glenn_food.picker_open", return_value=True),
        patch("maapetit.agent.glenn_food.price_rows", return_value=[cells]),
    ):
        with pytest.raises(Unreadable):
            verified_prices([53, 31], 2, 106)
        with pytest.raises(Unreadable):
            servings(Mock(), Mock(), target([31, 53]))


def test_keep_indices_are_per_physical_stack():
    dish = Dish(14, "果香鱼壶", 70, True, False, [53] * 9 + [31])
    assert selection([dish], {"14": list(range(9))}) == {14: (dish, {9})}
    for invalid in ({"14": [0, 0]}, {"14": [10]}, {"13": [0]}, {"14": [False]}):
        with pytest.raises(ValueError):
            selection([dish], invalid)


@pytest.mark.parametrize(
    ("text", "stamina"),
    [
        ("荤素菜·炖菜 增加 70 力气 生效时长 25秒", 70),
        ("Strength +80", 80),
        ("增加90力氣", 90),
    ],
)
def test_shop_stamina_order(text, stamina):
    from maapetit.agent.glenn_food import read_stamina

    assert read_stamina(text) == stamina


def test_failed_price_read_cancels_picker_before_retrying_grid():
    from maapetit.agent.glenn_food import select_servings

    view = Mock(stopped=False, panel="shop")
    popup = MagicMock()
    popup.__getitem__.return_value = 228
    with (
        patch("maapetit.agent.glenn_food.wait_frame", side_effect=[popup, "closed"]),
        patch("maapetit.agent.glenn_food.price_coins", return_value=[(301, 350)] * 3),
        patch("maapetit.agent.glenn_food.selected", return_value=True),
        patch("maapetit.agent.glenn_food.picker_open", side_effect=[True, True, False]),
        patch("maapetit.agent.glenn_food.scan_prices", side_effect=Unreadable("price")),
        pytest.raises(Unreadable, match="price"),
    ):
        target = Selection(Mock(), Dish(0, "料理", 70, False, False, [3, 3, 4]), {0})
        select_servings(view, Mock(), target, reduced=False, verify=Mock())
    assert view.panel == "shop"
    assert view.click.call_args.args == (521, 544)


def test_shop_switch_account_stops_before_any_game_input(tmp_path):
    from maapetit.agent.action import glenn_food as action

    with (
        patch.object(action, "app_root", return_value=tmp_path),
        patch.object(ShopView, "capture"),
        patch.object(action, "shop_uid", return_value="100000002"),
        patch.object(action, "ocr_worker", return_value=nullcontext((Mock(), Mock()))),
        patch.object(
            action,
            "read_json",
            side_effect=[
                [{"name": "料理", "id": "料理"}],
                {"scan": "s", "uid": "100000001"},
            ],
        ),
        patch.object(action, "filter_food") as start,
    ):
        with pytest.raises(Unreadable, match="账号"):
            action.run_shop(Mock(), {"scan": "s", "sell": {"0": [0]}})
        start.assert_not_called()


def test_stale_picker_page_cannot_pass_with_matching_count_and_total(target):
    from maapetit.agent import glenn_food as food

    # The real second page contains fourteen 32s. Reading the first page
    # twice also totals 896, but gives the wrong keep/sell split.
    cells = [[price_cell(i, y, price) for i in range(7)] for y, price in [(294, 31), (399, 33)]]
    stale = [(cell.y, cell.x) for row in cells for cell in row]
    with (
        patch.object(food, "price_rows", return_value=cells),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", return_value=stale),
        patch.object(food.task_time, "monotonic", side_effect=[0, 0.1, 1]),
        pytest.raises(Unreadable, match="翻页"),
    ):
        servings(MagicMock(stopped=False), MagicMock(), target([31] * 7 + [33] * 7 + [32] * 14))


@pytest.mark.parametrize(("remaining", "before", "after"), [(15, 294, 296), (14, 294, 330), (1, 308, 330)])
def test_picker_uses_row_motion_even_when_prices_are_identical(remaining, before, after):
    from maapetit.agent import glenn_food as food

    frames = iter([before, after])
    view = Mock(stopped=False, capture=lambda: next(frames))
    with (
        patch.object(food, "picker_open", return_value=True),
        patch.object(
            food,
            "price_coins",
            side_effect=lambda y: [(y, 350)] * 7 + [(y + 105, 350)] * 7,
        ),
    ):
        assert food.next_picker_page(view, (before, before + 105), remaining) == after


def test_stationary_inventory_with_duplicate_boundary_icons_is_not_a_new_page():
    from types import SimpleNamespace

    import numpy as np

    from maapetit.agent.glenn_food import GridSnapshot, overlap

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    rows = []
    for row in range(6):
        slots = [SimpleNamespace(cx=920 + 68 * col, cy=100 + 68 * row) for col in range(4)]
        for slot in slots:
            frame[slot.cy - 18 : slot.cy + 18, slot.cx - 18 : slot.cx + 18] = 40 * (row % 5)
        rows.append(slots)
    assert overlap(GridSnapshot.capture(frame, rows), frame, rows, rows) == 6
    with pytest.raises(Unreadable):
        overlap(GridSnapshot.capture(frame, rows), frame, rows, [*rows[:-1], rows[-1][:-1]])


def test_short_final_row_requires_an_edge_probe():
    from maapetit.agent import glenn_food as food

    rt = Mock()
    frame = rt.capture.return_value
    rows = [[Mock() for _ in range(4)], [Mock()]]
    with (
        patch.object(food, "grid_rows", return_value=rows),
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid", return_value=(frame, False)) as scroll,
        patch.object(food, "same_grid", return_value=True),
    ):
        assert len(list(food.grid(rt))) == 5
        scroll.assert_called_once_with(rt, food.GridSnapshot.capture.return_value.fingerprint, -5)
    with patch.object(food, "grid_rows", return_value=[]), pytest.raises(Unreadable):
        list(food.grid(rt))


def test_observed_bottom_bounce_still_scans_and_clears_the_final_page():
    from maapetit.agent import glenn_food as food

    rt, cursor = Mock(), Mock()
    first = [[Mock() for _ in range(4)]]
    last = [[Mock() for _ in range(4)], [Mock()]]
    with (
        patch.object(food, "grid_rows", side_effect=[first, last]),
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid", return_value=(Mock(), True)) as scroll,
        patch.object(food, "same_grid", return_value=False),
        patch.object(food, "require_frame", return_value=Mock()),
        patch.object(food, "overlap", return_value=1),
    ):
        assert list(food.grid(rt, cursor))[-1] == (4, last[-1][0], None)
        scroll.assert_called_once()
        assert cursor.clear.call_count == 2


def test_picker_waits_an_extra_frame_after_cancelling_the_previous_stack():
    from maapetit.agent import glenn_food as food

    view = Mock(stopped=False, panel="shop")
    previous = Mock(cancel_btn_xy=(965, 180))

    def scan(rt, slot, count, total, cursor):
        assert view.capture.call_count == 2
        cursor.released = Mock()
        return [2, 3]

    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch.object(food, "open_slot", return_value=(Mock(), False, False)),
        patch.object(food, "read_dish", return_value=lambda: ("dish", 10, 2, 5)),
        patch.object(food, "scan_servings", side_effect=scan),
        patch.object(food, "selected", return_value=False),
    ):
        cursor = food.ScanCursor(worker, previous)
        dish = food.inspect(view, 1, Mock(), Mock(), cursor)
        assert dish and dish.prices == [2, 3]
        view.click.assert_called_once_with(965, 180, post_delay=0)


@pytest.mark.parametrize("still_selected", [True, False])
def test_scrolling_relocates_only_the_verified_selected_tile(still_selected):
    from maapetit.agent import glenn_food as food

    view = Mock(picker_closed=False)
    cursor = food.ScanCursor(Mock())
    first = [Mock(cy=520) for _ in range(4)]
    retained = [Mock(cy=170) for _ in first]
    fresh = Mock()
    with (
        patch.object(food, "grid_rows", side_effect=[[first], [retained, [fresh]]]),
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid", return_value=(Mock(), True)),
        patch.object(food, "same_grid", return_value=False),
        patch.object(food, "overlap", return_value=1),
        patch.object(food, "selected", side_effect=[True, still_selected]),
        patch.object(food, "clear_slot") as clear,
        patch.object(food, "require_frame"),
    ):
        slots = food.grid(view, cursor)
        for slot in first:
            assert next(slots)[1] is slot
            cursor.previous = slot
        if not still_selected:
            with pytest.raises(Unreadable, match="原勾选"):
                next(slots)
            clear.assert_not_called()
            return
        assert next(slots)[1] is fresh
        assert cursor.previous is retained[-1]
        clear.assert_not_called()
        assert list(slots) == []
        clear.assert_called_once_with(view, retained[-1])


def test_reserve_checks_only_the_required_retained_stacks():
    mixed = Dish(0, "a", 70, False, False, [31, 53])
    small = Dish(1, "b", 30, True, False, [30])
    large = Dish(2, "c", 50, True, False, [22, 24, 26])
    dishes = [mixed, small, large]
    assert selection(dishes, {"0": [1]}, 70) == {0: (mixed, {0})}
    assert selection(dishes, {"0": [1]}, 220) == {
        0: (mixed, {0}),
        2: (large, {0, 1, 2}),
    }
    with pytest.raises(Unreadable):
        selection(dishes, {"0": [1]}, 251)


def test_scan_wont_scroll_away_from_residual_selection():
    from maapetit.agent import glenn_food as food

    rt = Mock(stopped=False)
    rt.ocr.return_value = [Mock(text="Sell (1)")]
    with (
        patch.object(food, "grid_rows", return_value=[[Mock()]]),
        patch.object(food.task_time, "monotonic", side_effect=[0, 0.1, 1]),
        patch.object(food, "scroll_grid") as scroll,
        pytest.raises(Unreadable, match="残留"),
    ):
        list(food.grid(rt, food.ScanCursor(Mock())))
    scroll.assert_not_called()


def test_prices_keep_order_and_duplicates_in_one_ocr_call():
    crops = [np.zeros((22, w, 3), np.uint8) for w in (38, 27, 27)]
    with (
        patch("maapetit.agent.glenn_food.recognize_line", return_value=[("200.56.56", 0.99)]) as line,
        patch("maapetit.agent.glenn_food.read_number") as single,
    ):
        assert read_price_row(Mock(), crops) == [200, 56, 56]
        assert line.call_args.args[1].shape == (22, 116, 3)
        single.assert_not_called()


@pytest.mark.parametrize("hit", [("5658", 1), ("56.58", 0.8), ("56.5B", 1), ("56.0", 1), ("56..58", 1)])
def test_uncertain_row_reads_each_price_from_its_own_crop(hit):
    crops = [np.zeros((22, 27, 3), np.uint8)] * 2
    with (
        patch("maapetit.agent.glenn_food.recognize_line", return_value=[hit]),
        patch("maapetit.agent.glenn_food.read_number", side_effect=[(56, 1), (None, 0), (58, 1)]),
    ):
        assert read_price_row(Mock(), crops) == [56, 58]


def test_input_quiet_retries_preserve_the_original_watermark(monkeypatch):
    from maapetit.agent.frame_stream import ReadFrame
    from maapetit.agent.glenn_food import wait_frame

    monkeypatch.setattr("time.perf_counter_ns", lambda: 1500)
    exchange = Mock(side_effect=[0, 0, 21])
    pixels = np.ones((1, 1, 3), dtype=np.uint8)
    reader = ReadFrame(exchange, lambda: pixels)
    reader.after_input()
    view = Mock()
    view.capture.side_effect = reader.borrow
    assert wait_frame(view, lambda frame: frame is pixels) is pixels
    assert [call.args[0] for call in exchange.call_args_list] == [15, 15, 15]


@pytest.mark.parametrize("timeout, attempts", [(0.18, 1), (1.2, 3)])
def test_quiet_retry_budget_never_falls_back_to_a_snapshot(timeout, attempts):
    from maapetit.agent.frame_stream import InputFrameQuiet
    from maapetit.agent.glenn_food import wait_frame

    view = Mock()
    view.capture.side_effect = InputFrameQuiet
    with pytest.raises(InputFrameQuiet):
        wait_frame(view, lambda _: True, timeout)
    assert view.capture.call_count == attempts


def test_stop_during_frame_wait_is_not_a_timeout():
    from maapetit.agent.daily.runtime import Runtime
    from maapetit.agent.glenn_food import wait_frame
    from maapetit.agent.task_control import TaskStopped

    context = Mock()
    context.get_node_data.return_value = {}
    context.tasker.stopping = False
    view = ShopView(Runtime(context), Mock())

    def stop(_):
        context.tasker.stopping = True
        return False

    with patch.object(view, "capture") as capture, pytest.raises(TaskStopped):
        wait_frame(view, stop)
    capture.assert_called_once()


def test_stopped_scan_does_not_retry_or_publish_a_partial_scan(tmp_path):
    from maapetit.agent.action import glenn_food as action
    from maapetit.agent.daily.runtime import Runtime
    from maapetit.agent.task_control import TaskStopped

    context = Mock()
    context.get_node_data.return_value = {}
    context.tasker.stopping = True
    with (
        patch.object(action, "app_root", return_value=tmp_path),
        patch.object(ShopView, "capture"),
        patch.object(action, "shop_uid", return_value="100000002"),
        patch.object(action, "read_json", return_value=[{"name": "料理", "id": "料理"}]),
        patch.object(action, "filter_food"),
        patch.object(action, "ocr_worker", return_value=nullcontext((Mock(), Mock()))),
        patch.object(action, "grid", return_value=[(0, Mock(), None)]),
        patch.object(action, "inspect", side_effect=Unreadable("滚动失败")) as inspect,
        patch.object(action, "write_json") as write_scan,
        pytest.raises(TaskStopped),
    ):
        action.run_shop(Runtime(context), {"scan": "s"})
    inspect.assert_called_once()
    write_scan.assert_not_called()


@pytest.mark.parametrize("fail", [False, True])
def test_detail_read_overlaps_release_and_checks_latest_frame_even_on_failure(fail):
    from maapetit.agent.glenn_food import ScanCursor

    reading, releasing = Event(), Event()
    main = get_ident()
    previous = Mock(cancel_btn_xy=(965, 180))
    current = Mock()
    view = Mock(panel="shop", stopped=False)
    verified = Mock()

    def read():
        assert get_ident() != main
        reading.set()
        assert releasing.wait(2)
        if fail:
            raise Unreadable("bad OCR")
        return "dish"

    def capture():
        assert get_ident() == main
        assert reading.wait(2)
        releasing.set()
        return verified

    view.capture.side_effect = capture
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch("maapetit.agent.glenn_food.task_time.monotonic", return_value=1.0),
        patch("maapetit.agent.glenn_food.selected", return_value=True) as badge,
        patch("maapetit.agent.glenn_food.verify_released", return_value=verified) as verify,
    ):
        cursor = ScanCursor(worker, previous)
        if fail:
            with pytest.raises(Unreadable, match="bad OCR"), cursor.focus(view, current, read):
                pytest.fail("failed OCR cannot open a picker")
        else:
            with cursor.focus(view, current, read) as dish:
                assert dish == "dish"
                verify.assert_not_called()
            assert cursor.before_click(view) is verified
        badge.assert_called_once_with(verified, previous)
        verify.assert_called_once_with(view, previous, deadline=pytest.approx(1.32))
        assert cursor.previous is current
    view.click.assert_called_once_with(965, 180, post_delay=0)


@pytest.mark.parametrize("still_selected", [True, False])
def test_slow_picker_consumes_release_timeout_but_retry_requires_a_fresh_badge(still_selected):
    from maapetit.agent import glenn_food as food

    view = Mock(stopped=False, panel="shop")
    previous = Mock(cancel_btn_xy=(965, 180))
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch.object(food.task_time, "monotonic", side_effect=[1.0, 1.5]),
        patch.object(food, "selected", side_effect=[True, still_selected]),
        patch.object(food, "wait_frame") as wait,
    ):
        cursor = food.ScanCursor(worker, previous)
        with cursor.focus(view, Mock(), lambda: "dish"):
            cursor.released = Mock()
        assert view.capture.call_count == 2
        if still_selected:
            assert view.click.call_count == 2
            wait.assert_called_once()
            assert cursor.released is wait.return_value
        else:
            view.click.assert_called_once()
            wait.assert_not_called()
            assert cursor.released is view.capture.return_value


def test_read_only_picker_proves_release_before_advancing_to_next_slot():
    from maapetit.agent.glenn_food import ScanCursor

    previous, current = Mock(cancel_btn_xy=(965, 180)), Mock()
    view = Mock(panel="shop", stopped=False)
    hovered = Mock()
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch("maapetit.agent.glenn_food.selected", return_value=False) as badge,
        patch("maapetit.agent.glenn_food.verify_released") as verify,
    ):
        cursor = ScanCursor(worker, previous)
        with cursor.focus(view, current, lambda: "dish"):
            badge.assert_not_called()
            cursor.released = hovered
        badge.assert_called_once_with(hovered, previous)
        verify.assert_not_called()
        assert cursor.before_click(view) is hovered


def test_picker_failure_back_in_shop_rechecks_release_without_the_old_frame():
    from maapetit.agent import glenn_food as food

    view = Mock(panel="shop", stopped=False)
    previous = Mock(cancel_btn_xy=(965, 180))
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch.object(food, "verify_released") as verify,
        patch.object(food, "selected") as badge,
    ):
        cursor = food.ScanCursor(worker, previous)
        with pytest.raises(Unreadable, match="interrupted"), cursor.focus(view, Mock(), lambda: "dish"):
            cursor.released = None
            raise Unreadable("interrupted")
        badge.assert_not_called()
        verify.assert_called_once()
        assert cursor.before_click(view) is verify.return_value


@pytest.mark.parametrize("stopped,panel", [(True, "shop"), (False, "picker")])
def test_interrupted_picker_does_not_retry_cancel(stopped, panel):
    from maapetit.agent.glenn_food import ScanCursor

    view = Mock(panel="shop", stopped=False)
    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch("maapetit.agent.glenn_food.verify_released") as verify,
    ):
        cursor = ScanCursor(worker, Mock(cancel_btn_xy=(965, 180)))
        with pytest.raises(Unreadable, match="interrupted"), cursor.focus(view, Mock(), lambda: "dish"):
            cursor.released = None
            view.stopped, view.panel = stopped, panel
            raise Unreadable("interrupted")
        verify.assert_not_called()
    view.click.assert_called_once_with(965, 180, post_delay=0)


def test_failed_game_action_drains_pending_recognition_before_retry():

    reading, failed, complete = Event(), Event(), Event()

    def read():
        reading.set()
        assert failed.wait(2)
        complete.set()

    def advance():
        assert reading.wait(2)
        failed.set()
        raise Unreadable("lost focus")

    with ThreadPoolExecutor(max_workers=1) as worker:
        with pytest.raises(Unreadable, match="lost focus"), pending_read(worker, read):
            advance()
        assert complete.is_set()


def test_failed_press_still_releases_before_aborting():
    from maapetit.agent.daily.runtime import Runtime
    from maapetit.agent.navigation.models import NavigationError

    context = Mock()
    context.get_node_data.return_value = {}
    context.tasker.stopping = False
    runtime = Runtime(context)
    runtime.controller = Mock()
    runtime._input = Mock()
    runtime.controller.post_touch_down.return_value.wait.return_value.succeeded = False
    with pytest.raises(NavigationError), runtime.foreground_click(800, 300):
        pytest.fail("must not proceed after a failed press")
    runtime.controller.post_touch_up.return_value.wait.assert_called_once()


def test_overlapping_final_page_only_recognizes_the_new_row():
    from maapetit.agent import glenn_food as food

    image = np.full((720, 1280, 3), 240, dtype=np.uint8)
    for y in [329, 435]:
        image[y - 6:y + 6, 359:375] = 40
    with (
        patch.object(food, "price_coins", return_value=[(329, 357), (435, 357)]),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "read_price_row", return_value=[29]) as read,
    ):
        cells = food.page_cells(image, 1)
        assert [(c.x, c.y) for c in cells] == [(357, 435)]
        with patch.object(food, "worker_ocr"):
            assert food._read_page(cells) == [29]
        read.assert_called_once()


def test_picker_ignores_one_pixel_jitter_until_both_rows_advance():
    from maapetit.agent import glenn_food as food

    view = Mock(stopped=False)
    view.capture.side_effect = [(296, 402), (298, 404)]
    with (
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", side_effect=lambda ys: [(y, 350) for y in ys for _ in range(7)]),
    ):
        assert food.next_picker_page(view, (295, 402), 60) == (298, 404)


def test_picker_needs_full_row_spacing_before_the_first_wheel():
    from maapetit.agent.glenn_food import picker_aligned

    assert not picker_aligned([(295, 350)] * 7 + [(399, 350)] * 7)
    assert picker_aligned([(293, 350)] * 7 + [(399, 350)] * 7)
    assert picker_aligned([(294, 350)] * 7 + [(399, 350)] * 7)
    assert not picker_aligned([(294, 350)] * 7 + [(398, 350)] * 7)

def test_release_frame_is_consumed_once_and_does_not_cross_pages():
    from maapetit.agent.glenn_food import ScanCursor

    view = Mock()
    released = np.zeros((1, 1, 3), np.uint8)
    cursor = ScanCursor(Mock(), released=released)
    assert cursor.before_click(view) is released
    view.capture.assert_not_called()
    assert cursor.before_click(view) is view.capture.return_value
    cursor.released = released
    cursor.clear(view)
    assert cursor.before_click(view) is view.capture.return_value


def test_scroll_ignores_stationary_apex_with_blank_space_above_grid():
    from maapetit.agent import glenn_food as food

    rt = Mock()
    apex = np.array([45.0])
    settled = np.array([1.0])
    rt.capture.side_effect = [apex, apex, apex, settled, settled, settled]
    with (
        patch.object(food, "wheel"),
        patch.object(food, "blank_edge", side_effect=lambda frame, ticks: frame is apex),
        patch.object(food, "compute_grid_fingerprint", side_effect=lambda frame: frame),
        patch.object(food, "grid_rows", side_effect=[[[Mock(cy=686)]], [[Mock(cy=99)]]]),
    ):
        frame, at_top = food.scroll_grid(rt, np.array([0.0]), 10)
        assert frame is settled and at_top


def test_scan_observes_page_and_dismissal_while_reading_frozen_prices():
    from maapetit.agent import glenn_food as food

    first, last = object(), object()
    reading, moving = (Event(), Event()), (Event(), Event())
    view = ShopView(Mock(capture_horizontal_scale=1, capture_vertical_scale=1), Mock(), panel="picker")

    def recognize(cells):
        i = 0 if len(cells) == 14 else 1
        reading[i].set()
        assert moving[i].wait(2)
        return [int(cell.patch[0, 0, 0]) for cell in cells]

    def rows(image, remaining):
        if image is last:
            assert remaining == 1
            return [[price_cell(365, 435, 9)]]
        assert image is first and remaining == 15
        return [[price_cell(365, y, 4)] * 7 for y in (293, 399)]

    def advance(rt, bounds, left, *, read_only):
        assert read_only
        assert bounds == (293, 399) and left == 1
        assert reading[0].wait(2)
        moving[0].set()
        return last

    def dismiss():
        assert reading[1].wait(2)
        moving[1].set()

    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch.object(food, "worker_ocr"),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", return_value=[(293, 350)] * 7 + [(399, 350)] * 7),
        patch.object(food, "price_rows", side_effect=rows),
        patch.object(food, "_read_page", side_effect=recognize),
        patch.object(food, "next_picker_page", side_effect=advance),
    ):
        assert food.scan_prices(view, first, 15, 65, worker, dismiss) == [4] * 14 + [9]


@pytest.mark.parametrize("tail", [1, 4, 7, 8, 11, 14])
@pytest.mark.parametrize("read_only", [True, False])
def test_tail_rebound_requires_exact_rows_and_only_allows_reading(tail, read_only):
    from maapetit.agent import glenn_food as food

    def rows(count, top, bottom):
        return [(top if i < 7 else bottom, 350 + i % 7 * 91) for i in range(count)]

    frames = iter(["stale", "partial", "rebound", "clamp"])
    seen = {
        "stale": rows(14, 294, 400),
        "partial": rows(tail - 1, 302, 408),
        "rebound": rows(tail, 302, 408),
        "clamp": rows(tail, 435 if tail <= 7 else 329, 435),
    }
    view = Mock(capture=lambda: next(frames))
    with (
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", side_effect=seen.__getitem__),
    ):
        final = food.next_picker_page(view, (293, 399), tail, read_only=read_only)
    assert final == ("rebound" if read_only else "clamp")


@pytest.mark.parametrize("title,energy", [("Fish Stew", "Strength +55"), ("鱼汤", "增加 55 力气")])
def test_single_line_label_uses_known_title_and_strength(title, energy):
    from maapetit.agent import glenn_food as food

    frame = np.full((720, 1280, 3), 220, np.uint8)
    view = Mock()
    with patch.object(food, "recognize_line", side_effect=[[(title, 0.99)], [(energy, 0.99)]]):
        assert food.read_label(view, food.label_crop(frame), {food.normalize(title): "stew"}) == ("stew", 55)
    view.ocr.assert_not_called()


@pytest.mark.parametrize("wrapped", [True, False])
def test_split_or_uncertain_label_falls_back_to_full_detail(wrapped):
    from maapetit.agent import glenn_food as food

    frame = np.full((720, 1280, 3), 220, np.uint8)
    if wrapped:
        frame[212:214, 700:742] = 35
    view = Mock()
    view.ocr.return_value = [
        Mock(text="Mixed", box=(1, 20)), Mock(text="Soup", box=(1, 37)), Mock(text="Strength +80", box=(1, 100))
    ]
    names = {"soup": "short", "mixedsoup": "full"}
    with patch.object(food, "recognize_line", side_effect=[[("Soup", 0.99)], [("Strength +60", 0.8)]]) as line:
        assert food.read_label(view, food.label_crop(frame), names) == ("full", 80)
    assert line.call_count == (0 if wrapped else 2)


@pytest.mark.parametrize("detected", ["Apple", "Apple Pie"])
def test_a_known_material_only_skips_the_detail_when_both_title_reads_agree(detected):
    from maapetit.agent import glenn_food as food

    view = Mock()
    view.ocr.side_effect = [
        [Mock(text=detected)],
        [Mock(text="Apple Pie", box=(0, 21)), Mock(text="Strength +60", box=(0, 90))],
    ]
    with patch.object(food, "recognize_line", return_value=[("Apple", 0.99)]):
        result = food.read_label(view, np.full((720, 1280, 3), 220, np.uint8), {"applepie": "pie", "apple": food.NonDish.MATERIAL})
    if detected == "Apple":
        assert result is food.NonDish.MATERIAL
        assert view.ocr.call_count == 1
    else:
        assert result == ("pie", 60)


def test_gold_inside_dish_artwork_is_not_an_extra_price_row():
    import cv2

    from maapetit.agent.glenn_food import price_coins

    frame = np.full((720, 1280, 3), 228, dtype=np.uint8)
    cv2.circle(frame, (365, 361), 24, (47, 66, 75), -1)
    for x, y in ((356, 299), (365, 361), (356, 405)):
        cv2.circle(frame, (x, y), 8, (40, 170, 232), -1)
    assert price_coins(frame) == [(299, 365), (405, 365)]


def test_picker_footer_survives_pointer_over_confirm_but_needs_both_buttons():
    from maapetit.agent.glenn_food import picker_open

    frame = np.full((720, 1280, 3), 220, np.uint8)
    frame[520:565, 420:630] = 47
    assert not picker_open(frame)
    frame[520:565, 650:855] = 47
    frame[531:558, 829:849] = (80, 195, 255)
    assert picker_open(frame)


def test_slow_first_page_does_not_delay_the_next_scroll_or_dismissal():
    from maapetit.agent import glenn_food as food

    closed = Event()
    view = ShopView(Mock(capture_horizontal_scale=1, capture_vertical_scale=1), Mock(), panel="picker")

    def recognize(cells):
        assert closed.wait(2)
        return [int(cell.patch[0, 0, 0]) for cell in cells]

    def read_page(frame, remaining):
        return [price_cell(365, 301, frame)] * min(14, remaining)

    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        patch.object(food, "worker_ocr"),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", return_value=[(293, 350)] * 7 + [(399, 350)] * 7),
        patch.object(food, "page_cells", side_effect=read_page),
        patch.object(food, "_read_page", side_effect=recognize),
        patch.object(food, "next_picker_page", side_effect=[2, 3]),
    ):
        prices = food.scan_prices(view, 1, 29, 45, worker, closed.set)
    assert prices == [1] * 14 + [2] * 14 + [3]


def test_two_line_title_preserves_reading_order_without_divider():
    from maapetit.agent.glenn_food import label_crop, title_line

    frame = np.full((720, 1280, 3), 230, np.uint8)
    frame[211:214, 660:680] = 30
    frame[226:229, 740:750] = 50
    frame[245:249, 620:820] = 10
    title = title_line(label_crop(frame))
    assert title is not None
    assert list(np.unique(title)) == [30, 50, 230]
    assert np.max(np.where(title == 30)[1]) < np.min(np.where(title == 50)[1])


@pytest.mark.parametrize(
    "message,expected",
    [
        ("This crop cannot be sold at Glenn's Goods right now because Today's Greenmarket is purchasing it in bulk.", True),
        ("今日菜市正在收购，无法出售", True),
        ("今日菜市正在大量收购该作物，格连商店暂不收购", True),
        ("今日菜市正在大量收购该作物", False),
        ("Today's Greenmarket", False),
        ("物品不可出售", False),
    ],
)
def test_market_refusal_requires_both_the_market_and_a_rejection(message, expected):
    from maapetit.agent.glenn_food import market_refusal

    view = Mock()
    view.runtime.capture_horizontal_scale = 1
    view.ocr.return_value = [Mock(text=message, score=0.98)]
    assert market_refusal(view, np.zeros((720, 1280, 3), np.uint8)) is expected


def _run_idle_ocr_agent(pipe):
    import os

    from maapetit.agent.image_ocr import ocr_worker
    from maapetit.paths import app_root

    with ocr_worker(app_root() / "resource") as (pool, ready):
        ready.result(timeout=30)
        pipe.send(pool.submit(os.getpid).result(timeout=5))
        pipe.recv()


def test_idle_ocr_worker_exits_when_agent_is_killed():
    import sys

    if sys.platform != "win32":
        pytest.skip("Checks a Windows process handle")
    import _winapi
    from multiprocessing import get_context

    ctx = get_context("spawn")
    parent, child = ctx.Pipe()
    with parent, child:
        agent = ctx.Process(target=_run_idle_ocr_agent, args=(child,))
        agent.start()
        child.close()
        try:
            assert parent.poll(45)
            process_terminate = 0x0001
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE | process_terminate, False, parent.recv())
            try:
                agent.kill()
                agent.join(5)
                assert not agent.is_alive()
                if _winapi.WaitForSingleObject(handle, 5000) != _winapi.WAIT_OBJECT_0:
                    _winapi.TerminateProcess(handle, 1)
                    pytest.fail("Idle OCR worker survived its agent")
            finally:
                _winapi.CloseHandle(handle)
        finally:
            if agent.is_alive():
                agent.kill()
            agent.join(5)


def test_scanner_reads_frozen_pages_in_a_controller_free_process():
    import os
    from functools import partial

    import cv2

    from maapetit.agent.glenn_food import _read_page, page_cells
    from maapetit.agent.image_ocr import ocr_worker
    from maapetit.paths import app_root

    frame = np.full((720, 1280, 3), 228, np.uint8)
    frame[520:565, 420:855] = 47
    cv2.circle(frame, (356, 299), 8, (40, 170, 232), -1)
    cv2.putText(frame, "42", (367, 305), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (60, 60, 60), 2, cv2.LINE_AA)

    # MaaAgentServer makes the entire parent process use its reverse socket.
    # A second thread or a new Tasker in this process would still share it.
    with ocr_worker(app_root() / "resource") as (worker, ready):
        ready.result(timeout=10)
        assert worker.submit(os.getpid).result(timeout=10) != os.getpid()
        with pending_read(worker, partial(_read_page, page_cells(frame, 1))) as page:
            assert page.result(timeout=10) == [42]


def test_exhausted_page_retry_does_not_publish_incomplete_inventory():
    from maapetit.agent.action import glenn_food as action

    view = ShopView(Mock(), Mock())
    with (
        patch.object(action, "filter_food"),
        patch.object(action, "grid", return_value=[(0, Mock(), None), (1, Mock(), None)]),
        patch.object(action, "inspect", side_effect=Unreadable("逐份列表未能确认翻页")) as inspect,
        patch.object(action, "picker_open", return_value=False),
        patch.object(action, "is_glenn_sell_screen", return_value=True),
        patch.object(action, "selected", return_value=False),
        patch.object(ShopView, "capture"),
        pytest.raises(Unreadable, match="翻页"),
    ):
        action._scan(view, {}, {}, {})
    assert inspect.call_count == 2


def test_checkbox_moves_to_next_cell_only_after_visual_feedback():
    from maapetit.agent.glenn_food import match_checks

    left, right = price_cell(365, 294, 53), price_cell(456, 294, 31)
    frames = [set(), set(), {left}, {left}, {left, right}]
    view = Mock()
    seen = []

    def capture():
        frame = frames.pop(0)
        seen.append(frame)
        return frame

    view.capture.side_effect = capture
    clicks = []
    with (
        patch("maapetit.agent.glenn_food.picker_open", return_value=True),
        patch("maapetit.agent.glenn_food.checked", side_effect=lambda frame, cell: cell in frame),
        patch("maapetit.agent.glenn_food.safe_click", side_effect=lambda *_args, **_kw: clicks.append(seen[-1]) or True),
    ):
        match_checks(view, [(left, True), (right, True)], view.capture())
    assert clicks == [set(), {left}]
    assert not frames


def test_shop_ocr_maps_filter_hits_back_to_the_original_panel():
    from maapetit.agent.img_types import OCRHit

    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[530:550, 860:904] = 255
    worker = Mock()
    worker.submit.return_value.result.return_value = [OCRHit("Food", (20, 180, 44, 20), 0.99)]
    hits = ShopView(Mock(), worker).ocr(roi=(840, 350, 214, 308), frame=frame)
    assert hits[0].center == (882, 540)
    assert np.array_equal(worker.submit.call_args.args[1], frame[350:658, 840:1054])


def test_tone_mapped_star_needs_gold_rim_as_well_as_cream_fill():
    from maapetit.agent.glenn_food import badges

    frame = np.zeros((100, 100, 3), np.uint8)
    slot = Mock(cx=50, cy=50)
    frame[60:80, 20:40] = (190, 220, 238)
    assert badges(frame, slot) == (False, False)
    frame[60:68, 20:40] = (50, 150, 230)
    assert badges(frame, slot) == (False, False)
    frame[64:68, 20:40] = (190, 220, 238)
    assert badges(frame, slot) == (False, True)


@pytest.mark.parametrize(("paper", "rim"), [(228, 254), (213, 237)])
def test_check_uses_rim_contrast_and_ignores_bright_dish(paper, rim):
    import cv2

    from maapetit.agent.glenn_food import checked

    image = np.full((100, 100, 3), paper, dtype=np.uint8)
    cell = price_cell(50, 99, 31)
    cv2.circle(image, (50, 50), 22, (255, 255, 255), -1)
    assert not checked(image, cell)
    cv2.circle(image, (50, 50), 32, (rim, rim, rim), 5)
    assert checked(image, cell)


def test_speculative_picker_never_changes_checks_if_details_changed(target):
    from maapetit.agent import glenn_food as food

    frame = np.full((720, 1280, 3), 225, np.uint8)
    frame[531, 812] = 60
    view = Mock(panel="shop", stopped=False)
    with (
        patch.object(food, "open_slot", return_value=(frame, False, False)),
        patch.object(food, "_read_details", return_value=("料理", 70, 2, 65)),
        patch.object(food.Picker, "open", return_value=frame),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food.Picker, "close") as close,
        patch.object(food, "scan_prices") as adjust,
        pytest.raises(Unreadable, match="库存"),
    ):
        food.preselect(view, Mock(selected_badge_roi=(900, 80, 20, 20)), {}, target([31, 33]))
    close.assert_called_once_with(confirm=False)
    adjust.assert_not_called()


def test_downward_scroll_accepts_a_clipped_first_row():
    from maapetit.agent import glenn_food as food

    settled = np.array([45.0])
    rt = Mock()
    rt.capture.side_effect = [settled, settled, settled]
    with (
        patch.object(food, "wheel"),
        patch.object(food, "blank_edge", return_value=False),
        patch.object(food, "compute_grid_fingerprint", side_effect=lambda frame: frame),
        patch.object(food, "grid_rows", return_value=[[Mock(cy=160)], [Mock(cy=575)]]),
    ):
        frame, at_end = food.scroll_grid(rt, np.array([0.0]), -5)
    assert frame is settled and not at_end


@pytest.mark.parametrize("text,score", [("2.120", 0.89), ("2120", 1.0), ("102.120", 1.0), ("2.1.20", 1.0)])
def test_unreliable_badge_pair_falls_back_to_independent_reads(text, score):
    from maapetit.agent import glenn_food as food

    crop = np.full((28, 20, 3), 255, np.uint8)
    with (
        patch.object(food, "badge_pair", return_value=[crop, crop]),
        patch.object(food, "recognize_line", return_value=[(text, score)]),
        patch.object(food, "read_slider", return_value=3),
        patch.object(food, "amount", return_value=125),
    ):
        assert food.stack_numbers(Mock(), food.Stack(crop, crop)) == (3, 125)


def test_picker_cancels_provisional_checks_when_equal_total_prices_move(target):
    from maapetit.agent import glenn_food as food

    view = Mock(stopped=False, panel="shop")
    plan = target([31, 53])
    plan.keep.add(0)
    cells = [price_cell(365, 301, 53), price_cell(456, 301, 31)]
    edited = Event()

    def recognize(page):
        assert edited.wait(timeout=2)
        return [53, 31]

    with (
        patch.object(food.Picker, "open", return_value="opened"),
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "page_cells", return_value=cells),
        patch.object(food, "_read_page", side_effect=recognize),
        patch.object(food, "match_checks", side_effect=lambda *_: edited.set()) as checks,
        patch.object(food, "require_frame", return_value="closed"),
        pytest.raises(Unreadable, match="单价已变化"),
    ):
        food.select_servings(view, Mock(), plan, reduced=False)
    checks.assert_called_once_with(view, [(cells[0], False), (cells[1], True)], "opened")
    assert [call.args for call in view.click.call_args_list] == [(829, 531), (521, 544)]
    assert view.panel == "shop"


@pytest.mark.parametrize(
    ("size", "natural"),
    [((1280, 720), (1280, 720)), ((1152, 720), (1280, 800)), ((1720, 720), (1720, 720))],
)
def test_shop_uses_views_at_natural_ui_scale(size, natural):
    from maapetit.agent.game_view import GameViewport
    from maapetit.agent.glenn_food_view import centered, detail, inventory

    viewport = GameViewport(size, 0, size[1])
    assert viewport.stream_size == natural
    w, h = natural
    frame = np.zeros((h, w, 3), np.uint8)
    assert GameViewport(natural, 0, h).natural(frame) is frame
    frame[h // 2, w // 2] = 11
    frame[h // 2, w - 20] = 22
    frame[100, w - 20] = 33
    for region in (centered(frame), detail(frame), inventory(frame)):
        assert np.shares_memory(region, frame)
    assert centered(frame)[360, 640, 0] == 11
    assert detail(frame)[360, 1260, 0] == 22
    assert inventory(frame)[100, 1260, 0] == 33


def test_taller_stream_keeps_controller_coordinates_even_when_it_falls_back():
    from maapetit.agent.daily.runtime import Runtime
    from maapetit.agent.game_view import GameViewport

    context = Mock()
    context.get_node_data.return_value = {}
    context.tasker.stopping = False
    runtime = Runtime(context)
    viewport = GameViewport((1152, 720), 0, 720)
    streamed = np.full((800, 1280, 3), 160, np.uint8)
    runtime.controller.cached_image = np.full((720, 1152, 3), 160, np.uint8)
    assert runtime.capture_natural(viewport, lambda: streamed) is streamed
    assert runtime.viewport.to_capture(1000, 360) == (900, 360)
    assert runtime.capture_natural(viewport, lambda: None).shape == streamed.shape
    assert runtime.viewport.to_capture(1000, 360) == (900, 360)


def test_preselection_consumes_hover_once_and_discards_it_on_input_or_slot_change():
    view = ShopView(Mock(), Mock())
    current, other = Mock(), Mock()
    image = np.zeros((720, 1280, 3), np.uint8)
    with patch.object(view, "capture", return_value=image.copy()) as capture:
        view.hovered = (current, image)
        assert view.before_selection(current) is image
        capture.assert_not_called()
        assert view.before_selection(current) is not image
        view.hovered = (current, image)
        assert view.before_selection(other) is not image
        assert view.before_selection(current) is not image
        view.hovered = (current, image)
        view.runtime.capture_horizontal_scale = view.runtime.capture_vertical_scale = 1
        view.move(0, 0)
        assert view.before_selection(current) is not image


def test_preselection_looks_ahead_only_to_targets_on_this_page():
    from maapetit.agent import glenn_food as food

    first = [Mock() for _ in range(4)]
    last = [Mock()]
    with (
        patch.object(food, "grid_rows", side_effect=[[first], [last]]),
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid", return_value=(Mock(), True)),
        patch.object(food, "same_grid", return_value=False),
        patch.object(food, "overlap", return_value=0),
    ):
        assert list(food.grid(Mock(picker_closed=False), targets={0, 3, 4})) == [
            (0, first[0], first[3]),
            (3, first[3], None),
            (4, last[0], None),
        ]


def test_preselection_waits_for_an_unchecked_hover_before_scrolling():
    from maapetit.agent import glenn_food as food

    view = Mock(picker_closed=True)
    row = [Mock(), Mock()]
    with (
        patch.object(food, "grid_rows", return_value=[row]),
        patch.object(food, "selected", side_effect=[True, False]),
        patch.object(food, "wait_for_hover") as hover,
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid") as scroll,
        patch.object(food, "overlap", return_value=1),
        patch.object(food, "same_grid", return_value=True),
    ):
        def scroll_after_hover(*_):
            hover.assert_called_once_with(view, view.capture.return_value, row[1])
            return Mock(), True

        scroll.side_effect = scroll_after_hover
        list(food.grid(view, targets={0}))
        scroll.assert_called_once()


def test_consecutive_market_refusals_require_a_fresh_toast():
    from maapetit.agent import glenn_food as food

    view = Mock(picker_closed=False)
    view.runtime.capture_horizontal_scale = 1
    cursor = food.ScanCursor(Mock())
    empty = np.zeros((720, 1280, 3), np.uint8)
    toast = empty.copy()
    toast[155:190, 520:760] = 255

    def response(rt, ready, timeout):
        assert not ready(toast)
        assert not ready(empty)
        return toast if ready(toast) else None

    with (
        patch.object(food, "badges", return_value=(False, False)),
        patch.object(food, "safe_click", return_value=True),
        patch.object(food, "selected", return_value=False),
        patch.object(food, "market_refusal", side_effect=lambda rt, img: img is toast),
        patch.object(food, "wait_frame", side_effect=response) as wait,
    ):
        cursor.toast_background = empty[155:190, 520:760].copy()
        view.capture.return_value = toast
        assert food.inspect(view, 2, Mock(), {}, cursor) is None
        wait.return_value = None
        wait.side_effect = None
        with pytest.raises(food.Unreadable, match="选中"):
            food.inspect(view, 3, Mock(), {}, cursor)


@pytest.mark.parametrize("recovered", [True, False])
def test_scan_restarts_only_if_a_required_row_stays_blank_after_scrolling(recovered):
    from maapetit.agent import glenn_food as food

    frame = np.full((720, 1280, 3), 235, np.uint8)
    view = Mock()
    view.capture.return_value = frame
    first = [(296, 350)] * 7
    second = first + [(402, 350)] * 7 if recovered else first
    with (
        patch.object(food, "picker_open", return_value=True),
        patch.object(food, "price_coins", side_effect=[first, second]),
    ):
        if recovered:
            assert food.next_picker_page(view, (294, 400), 37, read_only=True) is frame
        else:
            with pytest.raises(food.Unreadable, match="第二行"):
                food.next_picker_page(view, (294, 400), 37, read_only=True)
    assert view.capture.call_count == 2


@pytest.mark.parametrize("text,score", [("10400", 0.9999), ("10400", 0.7), ("10400x", 1.0)])
def test_stack_total_fallback_reads_the_entire_price(text, score):
    from maapetit.agent import glenn_food as food

    with (
        patch.object(food, "amount_badges", return_value=[(0, 0, 72, 28)]),
        patch.object(food, "recognize_line", return_value=[(text, score)]),
    ):
        frame = np.zeros((28, 72, 3), np.uint8)
        if text == "10400" and score >= 0.8:
            assert food.amount(Mock(), frame) == 10400
        else:
            with pytest.raises(food.Unreadable):
                food.amount(Mock(), frame)


def test_detail_panel_waits_for_left_margin_instead_of_bright_background():
    import numpy as np

    from maapetit.agent.glenn_food import details_visible

    frame = np.full((720, 1280, 3), (82, 185, 215), np.uint8)
    frame[:, 610:850] = (207, 224, 232)
    assert not details_visible(frame)
    frame[270:280, 576:582] = (214, 232, 240)
    assert not details_visible(frame)
    frame[:, 574:610] = (207, 224, 232)
    assert details_visible(frame)


def test_selected_badge_can_shift_first_column_without_moving_the_row():
    from types import SimpleNamespace

    import numpy as np

    from maapetit.agent.glenn_food import GridSnapshot, overlap

    def row(*ys):
        return [SimpleNamespace(cx=920 + 68 * col, cy=y) for col, y in enumerate(ys)]

    before = np.full((720, 1280, 3), 90, np.uint8)
    after = np.full_like(before, 100)
    rows = [row(433, 442, 443, 440), row(506, 506, 507, 507), row(580, 568, 582, 571)]
    new = [row(91, 92, 94, 94), row(156, 157, 159, 161), row(229, 219, 222, 234)]
    assert overlap(GridSnapshot.capture(before, rows), after, rows, new) == 3
    # An entire first row may gain badges during preselection.
    rows = [row(431, 432, 433, 434), row(500, 500, 501, 502), row(569, 568, 569, 570)]
    new = [row(87, 90, 91, 92), row(150, 157, 154, 155), row(219, 221, 226, 219)]
    assert overlap(GridSnapshot.capture(before, rows), after, rows, new) == 3
    after[140:180] = 245
    with pytest.raises(Unreadable):
        overlap(GridSnapshot.capture(before, rows), after, rows, new)


def test_checked_inventory_uses_icon_motion_when_badges_shift_row_centers():
    from types import SimpleNamespace

    from maapetit.agent.glenn_food import GridSnapshot, overlap

    # The same four rows moved 348 px. Raised quantity badges bias the
    # apparent centers in opposite directions across the two screenshots.
    before = np.random.default_rng(24).integers(0, 256, (800, 1280, 3), np.uint8)
    after = np.roll(before, -348, axis=0)

    def row(y):
        return [SimpleNamespace(cx=920 + 68 * col, cy=y) for col in range(4)]

    rows = [row(y) for y in (435, 506, 575, 644)]
    new = [row(y) for y in (92, 156, 221, 301)]
    assert overlap(GridSnapshot.capture(before, rows), after, rows, new) == 4
    after[193:249] = np.roll(after[193:249], 15, axis=0)
    with pytest.raises(Unreadable):
        overlap(GridSnapshot.capture(before, rows), after, rows, new)


def test_grid_matches_an_offset_icon_but_rejects_a_different_one():
    from maapetit.agent.glenn_food import GridSnapshot, match_icon
    from maapetit.agent.glenn_sell_vision import GridSlot

    rng = np.random.default_rng(42)
    frame = rng.integers(0, 256, size=(96, 96, 3), dtype=np.uint8)
    slot = GridSlot(0, 0, 48, 48, 1.0, False, False, False, (0, 0), (0, 0, 0, 0), (0, 0, 0, 0))
    error, shift = match_icon(GridSnapshot.capture(frame, [[slot]]), slot, np.roll(frame, (7, -5), (0, 1)), slot)
    assert error < 1 and shift == -7
    assert match_icon(GridSnapshot.capture(frame, [[slot]]), slot, np.flipud(frame), slot)[0] > 30


def test_price_and_inventory_apply_different_bounds_to_the_same_ocr_candidates():
    from maapetit.agent import glenn_sell_vision as vision

    with patch.object(vision, "recognize_line", return_value=[("10400", 0.99), ("52", 0.95)]):
        frame = np.zeros((28, 72, 3), np.uint8)
        assert vision.read_number(Mock(), frame) == (10400, 0.99)
        assert vision.read_number(Mock(), frame, max_value=9999) == (52, 0.95)
    assert vision.parse_positive_int_from_texts(iter(["slot 9", "×10000"])) == 10000
    assert vision.parse_positive_int_from_texts(iter(["12cm", "slot 10400"])) == 10400


def test_borrowed_frame_can_be_overwritten_while_ocr_and_scroll_are_pending():
    from maapetit.agent import glenn_food as food

    frame = np.zeros((800, 1280, 3), np.uint8)
    slot = Mock(cx=950, cy=120, selected_badge_roi=(920, 85, 30, 20))
    frame[85:105, 920:950] = 10
    frame[120, 950] = 20
    frame[40 + 187, 550] = 30
    frame[40 + 389, 600] = 40
    label = food.label_crop(frame)
    stack = food.Stack.capture(frame, slot)
    grid = food.GridSnapshot.capture(frame, [[slot]])
    frame.fill(255)
    assert np.all(stack.badge == 10)
    assert np.all(grid.icons[950, 120][16, 16] == 20)
    assert np.all(label[0, 0] == 30)
    assert np.all(stack.panel[0, 0] == 40)


def test_partial_row_after_scroll_still_requires_proven_overlap():
    from maapetit.agent import glenn_food as food

    old = [Mock() for _ in range(4)]
    clipped = [Mock(), Mock()]
    fresh = [Mock()]
    with (
        patch.object(food, "grid_rows", side_effect=[[old], [clipped, old, fresh]]),
        patch.object(food.GridSnapshot, "capture"),
        patch.object(food, "scroll_grid", return_value=(Mock(), True)),
        patch.object(food, "overlap", return_value=1) as match,
        patch.object(food, "same_grid", return_value=False),
    ):
        assert [slot for _, slot, _ in food.grid(Mock(picker_closed=False))] == old + fresh
        assert match.call_args.args[-1] == [old, fresh]


def test_clipped_badges_do_not_split_the_first_complete_inventory_row():
    from maapetit.agent import glenn_sell_vision as vision

    frame = np.zeros((720, 1280, 3), np.uint8)
    x, y, w, h = vision.GRID_REGION_ROI
    # Peaks from a 4K scroll with two partial tiles above the first full row.
    response = np.zeros((h, w), np.float32)
    for cx, cy in [(1079, 86), (1149, 86), (922, 124), (1001, 119), (1078, 134), (1142, 130)]:
        response[cy - y, cx - x] = 0.75
    with patch.object(vision.cv2, "filter2D", return_value=response):
        slots = vision.detect_grid_slots(frame)
    assert [(s.row, s.cx) for s in slots] == [(0, 1079), (0, 1149), (1, 922), (1, 1001), (1, 1078), (1, 1142)]

@pytest.mark.parametrize("action", ["move", "click", "foreground", "scroll"])
def test_input_watermark_excludes_frames_during_submission(action, monkeypatch):
    from contextlib import contextmanager
    from maapetit.agent.frame_stream import ReadFrame

    clock = [100]
    monkeypatch.setattr("time.perf_counter_ns", lambda: clock[0] * 100)
    exchange = Mock(return_value=130)
    pixels = np.zeros((2, 2, 3), np.uint8)
    reader = ReadFrame(exchange, lambda: pixels)
    runtime = Mock(capture_horizontal_scale=1, capture_vertical_scale=1)
    view = ShopView(runtime, Mock(), reader=reader, hovered=(Mock(), pixels))

    def submit(*args, **kwargs):
        assert view.hovered is None
        clock[0] = 120
        return True

    @contextmanager
    def foreground(*args):
        yield
        submit()

    runtime.foreground_click = foreground
    runtime.click = runtime.move = runtime.scroll_hovered = submit
    runtime.sleep.side_effect = lambda _: clock.__setitem__(0, 125)
    if action == "move":
        assert view.move(10, 20)
    elif action == "scroll":
        assert view.scroll(10, 20, -120)
    else:
        assert view.click(10, 20, post_delay=0 if action == "foreground" else 0.1)
    assert reader.borrow() is pixels
    exchange.assert_called_once_with(120)

@pytest.mark.parametrize("titles", [("", ""), ("Unknown", "Unknown"), ("Apple", "Pear")])
def test_inconclusive_titles_retry_and_abort_instead_of_skipping(titles):
    from maapetit.agent import glenn_food as food
    from maapetit.agent.action import glenn_food as action

    view = ShopView(Mock(), Mock())
    def inspect(*args):
        reader = Mock()
        reader.ocr.side_effect = [[Mock(text=text, box=(0, 21))] if text else [] for text in titles]
        return food.read_label(reader, np.full((140, 330, 3), 220, np.uint8),
                               {"apple": food.NonDish.MATERIAL, "pear": food.NonDish.MATERIAL})

    with (
        patch.object(food, "recognize_line", return_value=[]),
        patch.object(action, "filter_food"),
        patch.object(action, "grid", return_value=[(0, Mock(), None)]),
        patch.object(action, "inspect", side_effect=inspect) as attempt,
        patch.object(action, "picker_open", return_value=False),
        patch.object(action, "is_glenn_sell_screen", return_value=True),
        patch.object(action, "selected", return_value=False),
        patch.object(ShopView, "capture"),
        pytest.raises(Unreadable, match="料理名称"),
    ):
        action._scan(view, {}, {}, {})
    assert attempt.call_count == 2


def test_tree_fruit_aliases_do_not_shadow_recipe_names():
    from maapetit.agent.action.glenn_food import add_material_names
    from maapetit.agent.glenn_food import NonDish

    names = {"applepie": "pie"}
    add_material_names(names, ["苹果"], {"苹果": ["Apple", "蘋果", "Apple Pie"], "煮锅": ["Pot"]})
    assert names == {"applepie": "pie", "苹果": NonDish.MATERIAL, "apple": NonDish.MATERIAL, "蘋果": NonDish.MATERIAL}


def test_invalid_material_lists_cannot_turn_single_letters_into_known_materials():
    from maapetit.agent.action.glenn_food import add_material_names
    from maapetit.agent.glenn_food import NonDish

    names = {}
    add_material_names(names, "Apple", {})
    add_material_names(names, [None, "苹果", "梨"], {"苹果": "Apple", "梨": [1, "Pear"]})
    assert names == {"苹果": NonDish.MATERIAL, "梨": NonDish.MATERIAL, "pear": NonDish.MATERIAL}
