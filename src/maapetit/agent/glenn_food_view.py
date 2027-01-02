"""Map the independently anchored panels in Glenn's Goods to reference pixels."""

from collections.abc import Sequence
from concurrent.futures import Executor
from dataclasses import dataclass
from typing import Literal

import cv2

from maapetit.agent import video_annotations
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.frame_stream import ReadFrame
from maapetit.agent.game_view import GameViewport, desquash_frame
from maapetit.agent.glenn_goods import safe_point
from maapetit.agent.glenn_sell_vision import GridSlot
from maapetit.agent.image_ocr import worker_ocr
from maapetit.agent.img_types import Frame, OCRHit


def _read_crop(crop: Frame) -> list[OCRHit]:
    height, width = crop.shape[:2]
    return worker_ocr().ocr(roi=(0, 0, width, height), frame=crop)


def inventory(frame: Frame) -> Frame:
    """Inventory coordinates are relative to the right edge, including extra rows."""
    return frame[:, -1280:] if frame.ndim == 3 and frame.shape[1] > 1280 else frame


def detail(frame: Frame) -> Frame:
    top = (frame.shape[0] - 720) // 2
    return frame[top : top + 720, -1280:]


def centered(frame: Frame) -> Frame:
    top = (frame.shape[0] - 720) // 2
    left = (frame.shape[1] - 1280) // 2
    return frame[top : top + 720, left : left + 1280]


@dataclass
class ShopView:
    runtime: Runtime
    worker: Executor
    panel: Literal["shop", "picker", "filter"] = "shop"
    picker_closed: bool = False
    reader: ReadFrame | None = None
    controller_viewport: GameViewport | None = None
    hovered: tuple[GridSlot, Frame] | None = None

    def before_selection(self, slot: GridSlot) -> Frame:
        hovered, self.hovered = self.hovered, None
        if hovered and hovered[0] == slot:
            return hovered[1]
        return self.capture()

    @property
    def stopped(self) -> bool:
        return self.runtime.stopped

    def capture(self) -> Frame:
        self.hovered = None
        borrow = self.reader.borrow if self.reader else None
        if self.controller_viewport is None:
            return self.arrange(self.runtime.capture(reader=borrow))
        frame = self.runtime.capture_natural(self.controller_viewport, borrow)
        if self.panel == "picker":
            return centered(frame)
        if self.panel == "filter":
            return frame[-720:, -1280:]
        return frame

    def arrange(self, raw: Frame) -> Frame:
        """Restore UI scale for the initial controller screenshot or an uncovered UID sample."""
        rt = self.runtime
        frame = desquash_frame(raw, rt.capture_horizontal_scale)
        if rt.capture_vertical_scale < 1:
            frame = cv2.resize(frame, (1280, round(720 / rt.capture_vertical_scale)))
        return frame

    def point(self, x: int, y: int) -> tuple[int, int]:
        ax = 640 if self.panel == "picker" else 1280
        ay = 720 if self.panel == "filter" else 360
        if self.panel == "shop" and 880 <= x <= 1195:
            ay = 0
        return (
            round(ax + (x - ax) * self.runtime.capture_horizontal_scale),
            round(ay + (y - ay) * self.runtime.capture_vertical_scale),
        )

    def _submitted(self, succeeded: bool) -> bool:
        if succeeded and self.reader:
            self.reader.after_input()
        return succeeded

    def click(self, x: int, y: int, *, post_delay: float) -> bool:
        self.hovered = None
        if post_delay:
            succeeded = self._submitted(self.runtime.click(*self.point(x, y), post_delay=0))
            if succeeded:
                self.runtime.sleep(post_delay)
            return succeeded
        with self.runtime.foreground_click(*self.point(*safe_point(x, y))):
            pass
        return self._submitted(True)

    def move(self, x: int, y: int) -> bool:
        self.hovered = None
        return self._submitted(self.runtime.move(*self.point(x, y)))

    def scroll(self, x: int, y: int, dy: int) -> bool:
        self.hovered = None
        return self._submitted(self.runtime.scroll_hovered(*self.point(x, y), dy=dy))

    def ocr(self, *, roi: Sequence[int], frame: Frame | None = None) -> list[OCRHit]:
        source = self.capture() if frame is None else frame
        x, y, w, h = roi
        # Transfer only the natural-size panel region. Keep hit coordinates
        # in the caller's frame for filter clicks and video annotations.
        if self.panel == "shop" and y >= 600:
            # The Buy switch is bottom-left. The Sell button is bottom-right.
            source = source[-720:, :1280] if x < 250 else source[-720:, -1280:]
        crop = source[y : y + h, x : x + w].copy()
        hits = self.worker.submit(_read_crop, crop).result()
        mapped = []
        for hit in hits:
            left, top, width, height = hit.box
            mapped.append(OCRHit(hit.text, (left + x, top + y, width, height), hit.score, hit.video_score))
        if mapped:
            video_annotations.publish_frame_boxes(
                source, (hit.box for hit in mapped), label=video_annotations.Label.OCR,
                scores=(hit.video_score for hit in mapped),
            )
        return mapped
