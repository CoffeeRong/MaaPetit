"""L1 Navigation V2 输入租约协议与 16:9 原子键鼠/观测接口（零 Runtime 依赖）。

运行时实现 ``RuntimeNavInput`` 位于 ``l1/runtime_adapter.py``，仅由 ``wiring`` 构造并注入。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.v2_contracts import KeyMask, ScreenMetricProfile16x9


@dataclass(frozen=True, slots=True)
class OwnershipSnapshot:
    owned_keys: int
    owned_buttons: int
    in_flight: int
    release_fault: bool


class NavInputLease(Protocol):
    """L1 导航输入租约协议：所有键鼠、截屏与等待经由此接口下发并追踪持有计数。"""

    @property
    def stopped(self) -> bool: ...

    @property
    def profile(self) -> ScreenMetricProfile16x9: ...

    @property
    def focus_lost(self) -> bool: ...

    def capture_frame(self) -> Frame | None: ...

    def capture_motion_frame(self, deadline_ms: int) -> Frame | None:
        """Get fresh evidence only while the monotonic key lease permits it."""
        ...

    def key_down_mask(self, keys: KeyMask) -> bool: ...

    def key_up_mask(self, keys: KeyMask) -> bool: ...

    def tap_key_mask(self, keys: KeyMask, hold_ms: float = 55.0) -> bool: ...

    def send_relative_camera(self, dx: int, dy: int = 0) -> bool: ...

    def tap_point_16x9(self, x_1280: int, y_720: int, *, post_delay: float = 0.25) -> bool: ...

    def read_ocr_16x9(self, roi_1280: tuple[int, int, int, int]) -> str: ...

    def wait_slice(self, seconds: float) -> None: ...

    def set_calibration(self, deg_per_mouse_px: float) -> None: ...

    def read_ownership(self) -> OwnershipSnapshot: ...

    def release_all(self) -> OwnershipSnapshot: ...

    def log(self, message: str) -> None: ...

    def locate_on_map(
        self,
        pano_cache: Any,
        h_rect: Any,
        *,
        self_name: str = "",
        planet_name: str = "",
        predicted_xy: tuple[float, float] | None = None,
        motion_xy: tuple[float, float] | None = None,
        search_hint: tuple[float, float] | None = None,
        coord_mapper: Any = None,
    ) -> Any | None: ...


__all__ = [
    "NavInputLease",
    "OwnershipSnapshot",
]
