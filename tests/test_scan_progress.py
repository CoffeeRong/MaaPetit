"""Progress owns no game input, report or data files."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.layers.l1.overlay import _thumbnails, guarded
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.shared.l4.scan_progress import scan_progress
from maapetit.agent.task_control import TaskStopped


def test_hidden_scans_never_open_a_window_or_consult_a_clock():
    task = SimpleNamespace(overlay=Mock(side_effect=AssertionError), now=Mock(side_effect=AssertionError))
    with scan_progress(task, {"scan_overlay": False}) as show:
        assert not show.enabled
        show("start")
        show.cells("title", "detail", {}, force=True)
    task.overlay.assert_not_called()


@pytest.mark.parametrize("error", [None, MacroFailed, TaskStopped])
def test_scans_close_once_flush_the_latest_update_and_stop_immediately(error):
    events = []

    @contextmanager
    def window():
        events.append("open")
        try:
            yield lambda text, images: events.append(text)
        finally:
            events.append("close")

    def run():
        with scan_progress(SimpleNamespace(overlay=window, now=lambda: 0), {}) as show:
            show("start")
            for i in range(50):
                show(str(i))
            if error:
                raise error("end")
    if error:
        with pytest.raises(error):
            run()
    else:
        run()
    assert events == (["open", "start", "close"] if error is TaskStopped else ["open", "start", "49", "close"])


def test_last_six_crops_and_immediate_clear_after_success():
    from contextlib import nullcontext
    calls = []
    task = SimpleNamespace(now=lambda: 0, overlay=lambda: nullcontext(lambda *args: calls.append(args)))
    unresolved = {i: np.full((6, 6, 3), i, np.uint8) for i in range(9)}
    with scan_progress(task, {}) as show:
        show.cells("列表", "已检查 9 格", unresolved)
        unresolved.clear()
        show.cells("列表", "已检查 9 格", unresolved)
        assert calls[1][1] == () and "待核对" not in calls[1][0]
    assert len(calls) == 2 and "待核对 9 格" in calls[0][0]
    assert [int(pic[0, 0, 0]) for pic in calls[0][1]] == list(range(3, 9))


def test_invalid_crop_does_not_drop_other_pictures_and_focus_loss_hides_the_window():
    valid = np.full((24, 24, 3), 4, np.uint8)
    thumbs = _thumbnails([valid[:, :, 0], valid, valid.astype(float)], 30)
    assert len(thumbs) == 1 and thumbs[0].shape == (30, 30, 4)
    window = Mock()
    show = guarded(Mock(), window, 1, service=lambda: None, foreground=lambda _: False)
    show("text", [valid])
    window.hide.assert_called_once()
    window.show.assert_not_called()


@pytest.mark.parametrize("width,height", [(1280, 720), (1440, 900), (1920, 1080), (2560, 1600), (3440, 1440)])
def test_six_previews_fit_a_single_row(width, height):
    from maapetit.agent.layers.l1.overlay import GAP, MAX_PICTURES, PADDING, _thumbnail_side

    panel = min(round(width * .31), 480)
    side = _thumbnail_side(panel, max(15, min(27, round(height * .023))))
    assert side >= 30
    assert 2 * PADDING + MAX_PICTURES * side + (MAX_PICTURES - 1) * GAP <= panel
