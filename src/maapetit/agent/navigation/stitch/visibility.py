"""Keep HUD pixels out of the exported image, without inventing missing scenery."""
from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

from maapetit.agent.diagnostics import diagnostic_image
from maapetit.agent.img_types import Frame
from .._panorama_water import SeaModel
from ..seam_compositor import composite_rows


def uid_mask(roi: tuple[int, int, int, int]) -> Frame:
    """Apply the shared UID policy in the 16:9 reference frame, before cropping."""
    blank = np.full((720, 1280), 255, np.uint8)
    allowed, _ = diagnostic_image(blank, full_frame=True, roi=roi, capture_size=(1280, 720))
    return cv2.bitwise_not(allowed)


def compose(
    images: Sequence[Frame], origins: Sequence[tuple[int, int]], rows: Sequence[Sequence[int]],
    pairs: Sequence[tuple[int, int]], *, valid: Frame | None, private: Frame | None,
    hd: bool = False, model: SeaModel | None = None,
) -> tuple[Frame, Frame, Frame]:
    """Consume aligned views and return pixels, visible coverage and the geometric crop extent.

    Apply the same exclusion to both solvers here. The crop may span an unobserved
    corner, but the coverage used for PNG alpha must never mark it as visible.
    """
    if private is not None:
        valid = _exclude_private(images, valid, private)
    canvas, coverage = composite_rows(
        images, origins, rows, pairs, tile_valid_mask=valid,
        protect_highlights=hd, skip_blank_pixels=hd, align_rows=hd, model=model,
    )
    extent = coverage if private is None else _crop_extent(coverage, origins, private)
    return canvas, coverage, extent


def _exclude_private(images: Sequence[Frame], valid: Frame | None, private: Frame) -> Frame:
    """After registration, clear excluded samples before gain fitting, warping seams or blending."""
    hidden = private != 0
    if hidden.shape != images[0].shape[:2]:
        raise ValueError("隐私遮罩与图块尺寸不一致")
    for tile in images:
        tile[hidden] = 0
    visible = np.where(hidden, np.uint8(0), np.uint8(255))
    return visible if valid is None else cv2.bitwise_and(visible, valid)


def _crop_extent(coverage: Frame, origins: Sequence[tuple[int, int]], private: Frame) -> Frame:
    extent = coverage.copy()
    x, y, w, h = cv2.boundingRect(private)
    if w and h:
        patch = private[y:y+h, x:x+w]
        for ox, oy in origins:
            view = extent[oy+y:oy+y+h, ox+x:ox+x+w]
            cv2.bitwise_or(view, patch, dst=view)
    return extent


def transparent_gaps(image: Frame, coverage: Frame) -> tuple[Frame, int]:
    missing = coverage.size - cv2.countNonZero(coverage)
    if missing:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
        image[coverage == 0] = 0
        image[:, :, 3] = coverage
    return image, missing
