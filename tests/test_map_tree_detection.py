"""地图伐木近景模型的输入、类别、定位及落斧前保护。"""
from __future__ import annotations

from unittest.mock import Mock

import numpy as np
import pytest

from maapetit.agent.navigation import tree_detection as scene
from maapetit.agent.navigation.v2_contracts import NavPlanError
from maapetit.agent.next.l2 import nav_perception as perception
from maapetit.agent.next.l3.station import LoggingJob
from maapetit.agent.task_control import TaskStopped


def _frame():
    return np.full((720, 1280, 3), (32, 64, 128), np.uint8)


def _output(*hits):
    # 输入屏幕像素，1280×720 居中缩放到 640×360 后左右无填充、上下各 140。
    output = np.zeros((1, 8, max(1, len(hits))), np.float32)
    for i, (label, x, bottom, height, score) in enumerate(hits):
        output[0, :4, i] = (x / 2, 140 + (bottom - height / 2) / 2, 80, height / 2)
        output[0, 4 + label, i] = score
    return output


def _detector(monkeypatch, *hits):
    monkeypatch.setattr(scene, "_load_onnx_net", lambda *a, **kw: object())
    detector = scene.SceneTreeDetector()
    monkeypatch.setattr(scene, "_infer_net", lambda *a: _output(*hits))
    return detector


def test_rgb_letterbox_and_class_aware_nms():
    box = scene._Letterbox(1280, 720)
    tensor = box.input(_frame())
    assert tensor.shape == (1, 3, 640, 640) and tensor.dtype == np.float32
    assert np.allclose(tensor[0, :, 139, 320], 114 / 255)
    assert np.allclose(tensor[0, :, 140, 320], np.array([128, 64, 32]) / 255)
    detections = box.boxes(_output(
        (0, 640, 355, 200, .95), (0, 641, 355, 200, .90), (1, 640, 355, 200, .84),
        (0, 600, 20, 120, .10), (2, 600, 100, 40, float("nan")),
    ))
    assert detections == [("tree_mature", 640., 355., 200.), ("tree_medium", 640., 355., 200.)]


@pytest.mark.parametrize("label,expected", [(0, "tree_mature"), (1, None), (2, "bamboo"), (3, "cactus")])
def test_harvestable_classes_are_distinct_from_medium(monkeypatch, label, expected):
    detector = _detector(monkeypatch, (label, 640, 360, 250, .85))
    assert detector.confirm(_frame(), (640, 350)) == expected


@pytest.mark.parametrize("hits", [
    [], [(0, 640, 350, 200, .44)], [(0, 640, 350, 58, .82)], [(0, 813, 350, 200, .85)],
    [(0, 640, 590, 350, .9)], [(0, 640, 355, 200, .9), (0, 741, 360, 210, .8)],
    [(0, 640, 355, 200, .9), (1, 652, 350, 205, .8)],
])
def test_weak_far_and_ambiguous_detections_reject(monkeypatch, hits):
    assert _detector(monkeypatch, *hits).confirm(_frame(), (640, 350)) is None


def test_missing_weights_and_invalid_output_stop_without_swing(monkeypatch):
    controls = Mock()
    tools = perception.LoggingTools(controls)
    monkeypatch.setattr(scene, "_get_model", lambda *_: None)
    with pytest.raises(NavPlanError, match="TreeModelUnavailable"):
        LoggingJob(tools, Mock()).visit(heading=0, auto_eat=False)
    assert not controls.pulse.called and not controls.equip_axe.called
    detector = _detector(monkeypatch)
    monkeypatch.setattr(scene, "_infer_net", lambda *_: np.zeros((1, 6, 100), np.float32))
    with pytest.raises(NavPlanError, match="TreeModelUnavailable"):
        detector.confirm(_frame(), (640, 350))


def test_two_stable_frames_required_again_after_facing(monkeypatch):
    model, controls = Mock(), Mock()
    controls.frame.return_value = _frame()
    model.confirm.side_effect = ("tree_mature", "tree_mature", "tree_mature", "bamboo")
    monkeypatch.setattr(perception, "scene_tree_detector", lambda: model)
    monkeypatch.setattr(perception, "trunk_ahead", lambda _: (640, 350))
    job = LoggingJob(perception.LoggingTools(controls), Mock())
    result = job.visit(heading=90, auto_eat=False)
    assert result.state == "skipped" and result.swings == 0
    controls.pulse.assert_called_once_with("forward", .06)


def test_cancellation_during_inference_never_sends_input(monkeypatch):
    model, controls = Mock(), Mock()
    controls.frame.return_value = _frame()
    controls.guard.side_effect = TaskStopped("stop")
    monkeypatch.setattr(perception, "scene_tree_detector", lambda: model)
    monkeypatch.setattr(perception, "trunk_ahead", lambda _: (640, 350))
    with pytest.raises(TaskStopped):
        perception.LoggingTools(controls).confirmed()
    assert model.confirm.called and not controls.pulse.called
