"""The shared scan rules work without an account or a game window."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent import performance
from maapetit.agent.layers.l1 import Observation, TextHit
from maapetit.agent.shared.readings import Agreement, agreed, read_views
from maapetit.agent.shared.scan_views import Alternate, record


@pytest.fixture
def counters(tmp_path):
    profile = performance.Performance("scan", tmp_path)
    token = performance._ACTIVE.set(profile)
    try:
        yield profile.counters
    finally:
        performance._ACTIVE.reset(token)


def test_same_frame_same_reader_and_options_only(counters):
    image = np.zeros((16, 16, 3), np.uint8)
    obs = Observation(image)
    roi = (0, 0, 4, 4)
    hit = TextHit("test", 0.9)
    ops = SimpleNamespace(read=Mock(side_effect=lambda *args, **kwargs: [hit]))
    obs.ocr(ops).read(roi).clear()
    assert obs.ocr(ops)(image, roi) == [hit]
    assert counters == {"scan.ocr.miss": 1, "scan.ocr.hit": 1}
    for option in (dict(zoom=2), dict(width_scale=2), dict(min_score=0.5), dict(anchor="hud")):
        obs.ocr(ops).read(roi, **option)
    obs.ocr(ops).read((1, 0, 4, 4))
    obs.ocr(ops)(image.copy(), roi)
    Observation(image).ocr(ops).read(roi)
    assert ops.read.call_count == 8
    other = SimpleNamespace(read=Mock(return_value=[]))
    assert obs.ocr(other).read(roi) == obs.ocr(other).read(roi) == []
    assert other.read.call_count == 1


def test_ocr_errors_do_not_poison_the_frame_and_space_is_bounded():
    frame = Observation(np.zeros((16, 64, 3), np.uint8))
    ops = SimpleNamespace(read=Mock(side_effect=[RuntimeError(), *([[]] * 36)]))
    ocr = frame.ocr(ops)
    with pytest.raises(RuntimeError):
        ocr.read((0, 0, 1, 1))
    for x in range(33):
        ocr.read((x, 0, 1, 1))
    ocr.read((32, 0, 1, 1))
    ocr.read((0, 0, 1, 1))
    assert ops.read.call_count == 35


def test_keep_one_other_view_by_rank_without_voting():
    first, middle, last = (np.array([i]) for i in range(3))
    views = Alternate(first)
    views.offer(first, 9)
    assert views.other is None
    views.offer(last, 1)
    views.offer(middle, 2)
    views.offer(last, 2)
    assert views.primary is first and views.other is middle
    read = Mock(side_effect=lambda image: int(image[0]))
    assert list(read_views([first, middle, first, last], read)) == [0, 1, 0, 2]
    assert read.call_count == 3
    result = Agreement(None)
    result.add(0)
    assert result.value == 0
    for value in (1, 0, None, 0):
        result.add(value)
    assert result.value is None and result.conflict
    assert agreed([None, False, None]) is False


def test_each_outcome_is_exclusive_and_rechecks_are_counted_separately(counters):
    record("bag.name", initial=True, resolved=True)
    record("bag.name", initial=False, resolved=True, rechecked=True)
    record("bag.name", initial=True, resolved=False, rechecked=True, conflict=True)
    record("bag.name", initial=False, resolved=False)
    assert counters == {"scan.bag.name.direct": 1, "scan.bag.name.recovered": 1, "scan.bag.name.conflict": 1,
                        "scan.bag.name.unknown": 1, "scan.bag.name.rechecked": 2}
