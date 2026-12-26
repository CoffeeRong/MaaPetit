"""仅供地图巡回伐木使用的近景树种复核。模型规格与来源见 THIRD_PARTY_NOTICES。"""
from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

from maapetit.agent.coastal_ai import _get_model, _infer_net, _load_onnx_net, _net_ready
from maapetit.agent.daily.runtime import RESOURCE
from maapetit.agent.img_types import Frame
from maapetit.agent.ort_ctypes import DmlCacheKey
from .v2_contracts import NavPlanError

_SIDE = 640
_CLASSES = ("tree_mature", "tree_medium", "bamboo", "cactus")
_SCORE = .45
_NMS_IOU = .45


@dataclass(frozen=True)
class _Letterbox:
    width: int
    height: int

    def _geometry(self) -> tuple[int, int, int, int]:
        scale = _SIDE / max(self.width, self.height)
        w, h = max(1, round(self.width * scale)), max(1, round(self.height * scale))
        return w, h, (_SIDE - w) // 2, (_SIDE - h) // 2

    def input(self, frame: Frame) -> Frame:
        w, h, left, top = self._geometry()
        canvas = np.full((_SIDE, _SIDE, 3), 114, dtype=np.uint8)
        interpolation = cv2.INTER_AREA if w < self.width else cv2.INTER_LINEAR
        canvas[top:top+h, left:left+w] = cv2.resize(frame[:, :, :3], (w, h), interpolation=interpolation)
        return cv2.dnn.blobFromImage(canvas, scalefactor=1 / 255, swapRB=True)

    def boxes(self, output: Frame) -> list[tuple[str, float, float, float]]:
        """将 YOLO11 的 [1, 4+类别数, N] 输出还原为屏幕上的类别、底边中心和框高。"""
        if output.ndim != 3 or output.shape[:2] != (1, 4 + len(_CLASSES)) or not output.shape[2]:
            raise ValueError("tree_v2 output shape")
        rows = output[0].T
        good = np.isfinite(rows).all(axis=1) & (rows[:, 2:4] > 0).all(axis=1)
        rows = rows[good & (rows[:, 4:].max(axis=1) >= _SCORE) & (rows[:, 4:] <= 1).all(axis=1)]
        if not len(rows):
            return []
        w, h, left, top = self._geometry()
        centers, sizes = rows[:, :2], rows[:, 2:4]
        origin, scale = np.array([left, top]), np.array([self.width / w, self.height / h])
        lo = np.maximum(0., (centers - sizes / 2 - origin) * scale)
        hi = np.minimum([self.width, self.height], (centers + sizes / 2 - origin) * scale)
        labels = rows[:, 4:].argmax(axis=1)
        boxes = np.column_stack((lo, hi - lo))
        result = []
        for category, name in enumerate(_CLASSES):
            ids = np.flatnonzero((labels == category) & ((hi - lo) > 0).all(axis=1))
            if not len(ids):
                continue
            scores = rows[ids, 4 + category]
            kept = cv2.dnn.NMSBoxes(boxes[ids].tolist(), scores.tolist(), 0., _NMS_IOU)
            for i in kept:
                x, y, bw, bh = boxes[ids[i]]
                result.append((name, float(x + bw / 2), float(y + bh), float(bh)))
        return result


class SceneTreeDetector:
    def __init__(self) -> None:
        self._net = _load_onnx_net(
            RESOURCE / "model" / "tree" / "tree_v2.onnx", warmup_shape=(1, 3, _SIDE, _SIDE),
        )

    @property
    def ready(self) -> bool:
        return _net_ready(self._net)

    def confirm(self, frame: Frame, trunk: tuple[float, float]) -> str | None:
        """只接受与近处树干一致的单一可采目标。相邻树、二级树和画面下沿截断框不能代替目标。"""
        if self._net is None:
            raise NavPlanError("TreeModelUnavailable")
        height, width = frame.shape[:2]
        if not width or not height or frame.ndim != 3 or frame.shape[2] < 3:
            return None
        letterbox = _Letterbox(width, height)
        try:
            detections = letterbox.boxes(_infer_net(self._net, letterbox.input(frame)))
        except (cv2.error, OSError, RuntimeError, ValueError) as exc:
            raise NavPlanError("TreeModelUnavailable") from exc
        tx, ty = trunk
        nearby = [name for name, x, bottom, h in detections
                  if h >= .16 * height and .18 * height <= bottom < .98 * height
                  and math.hypot((x - tx) / width, (bottom - ty) / height) <= .105]
        return nearby[0] if len(nearby) == 1 and nearby[0] != "tree_medium" else None


_models: dict[DmlCacheKey, SceneTreeDetector | None] = {}


def scene_tree_detector() -> SceneTreeDetector:
    try:
        model = _get_model(_models, SceneTreeDetector)
    except (cv2.error, OSError, RuntimeError, ValueError) as exc:
        raise NavPlanError("TreeModelUnavailable") from exc
    if model is None:
        raise NavPlanError("TreeModelUnavailable")
    return model
