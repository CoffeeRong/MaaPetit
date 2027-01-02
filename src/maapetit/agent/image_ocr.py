"""Controller-free Maa OCR for images already owned by a worker."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import contextmanager
from multiprocessing import get_context, parent_process
import os
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from maa.define import RecognitionDetail
    from maa.tasker import Tasker

from maapetit.agent.img_types import Frame, OCRHit


_worker: ImageOCR | None = None


def _watch_agent() -> None:
    # spawn already owns a sentinel for this exact parent, even if its PID is reused.
    # An idle pool worker can otherwise wait forever on its queue after an agent crash.
    agent = parent_process()
    if agent is None:
        raise RuntimeError("OCR worker has no parent process")

    def exit_on_parent_death() -> None:
        agent.join()
        os._exit(1)

    Thread(target=exit_on_parent_death, daemon=True, name="ocr-agent-watch").start()


def _load(bundle: Path) -> None:
    global _worker
    import numpy as np

    _worker = ImageOCR(bundle)
    # Maa loads both networks on the first recognition, not on post_bundle.
    # Pay this cost while the parent imports actions and focuses the game.
    blank = np.zeros((25, 160, 3), dtype=np.uint8)
    _worker.ocr(frame=blank, roi=(0, 0, 160, 25))


def worker_ocr() -> ImageOCR:
    if _worker is None:
        raise RuntimeError("OCR worker not initialized")
    return _worker


type OCRWorker = tuple[ProcessPoolExecutor, Future[None]]


@contextmanager
def ocr_worker(bundle: Path) -> Generator[OCRWorker]:
    # MaaAgentServer replaces the process-wide Maa API with IPC proxies.
    # Spawn a fresh interpreter so OCR has a real Tasker and no agent socket.
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"), initializer=_watch_agent) as pool:
        yield pool, pool.submit(_load, bundle)


class ImageOCR:
    """One serial local recognizer. Never share the agent's reverse IPC channel."""

    def __init__(self, bundle: Path):
        from maa.library import Library
        from maa.resource import Resource
        from maa.tasker import Tasker

        # Maa 5.14 supports resource-only tasks, but Tasker.bind in the Python
        # wrapper requires a controller too. Keep the resource alive as bind does.
        self.context = Tasker()
        resource = Resource()
        resource.use_cpu()
        if not resource.post_bundle(bundle).wait().succeeded:
            raise ValueError("无法加载本地 OCR 资源")
        self.context._resource_holder = resource
        if not Library.framework().MaaTaskerBindResource(self.context._handle, resource._handle):
            raise ValueError("无法绑定本地 OCR 资源")

    def ocr(self, *, roi: Sequence[int], frame: Frame | None = None) -> list[OCRHit]:
        from maapetit.agent.daily.runtime import _extract_ocr_hits

        if frame is None:
            raise ValueError("本地识别需要已截取的画面")
        return _extract_ocr_hits(recognize(self.context, frame, roi))


def recognize(tasker: Tasker, frame: Frame, roi: Sequence[int], *, only_rec: bool = False) -> RecognitionDetail | None:
    from maa.pipeline import JOCR, JRecognitionType

    x, y, w, h = roi
    params = JOCR(roi=(x, y, w, h), expected=[".*"], only_rec=only_rec)
    try:
        result = tasker.post_recognition(JRecognitionType.OCR, params, frame).wait().get()
        if not result or not result.nodes:
            raise ValueError("本地 OCR 任务未返回结果")
        return result.nodes[-1].recognition
    finally:
        # The tasker retains image results for queries. The returned detail
        # owns its Python data and this tasker has no other consumers.
        tasker.clear_cache()
