"""The L1 adapter over the stable edition's ``Runtime``: the construction entry of L1.

Only ``maapetit.agent.next.wiring`` constructs it (``runtime_ops``), once per callback, and
hands the same instance to every L2 component of that callback, so that an input sent
through one component makes every other component's observations stale too. It is not
re-exported from ``maapetit.agent.next.l1``; ``tests/test_next_layers.py`` checks that no
other production module imports it.

``native_click`` and ``native_wheel`` go through ``native_input``, the foreground Win32 path. They exist on
Windows only; elsewhere both report ``NOT_SENT`` and the caller goes on with its next way.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
import sys
import time
from typing import Any

import cv2

from maapetit.agent import video_annotations
from maapetit.agent.game_view import GameViewport, ocr_roi, parse_game_frame
from maapetit.agent.img_types import Frame
from maapetit.agent.task_control import TaskStopped, active_session

from .native_input import native_input
from .ops import NOT_SENT, REPEAT_INTERVAL, STALE, Command, Observation, Sent, TextHit

STOPPED = "任务已停止"
WINDOWS = sys.platform == "win32"


def runtime_ops(context: Any) -> "RuntimeOps":
    """The one adapter of a callback, over a ``Runtime`` built from its context."""
    from maapetit.agent.daily.runtime import Runtime

    return RuntimeOps(Runtime(context))


class RuntimeOps:
    """``BasicOps`` backed by the stable edition's ``Runtime``.

    Observation validity is (host focus generation, this adapter's invalidation version).
    The focus part is read from the host's session and never changed here; the version
    goes up with every command that may have reached the game, sent or uncertain.

    An aimed command checks its ``basis`` right before sending (after the stop check) and
    sends nothing when it is no longer current. A focus loss that ``Runtime`` itself waits out
    inside the input call happens after that check: the command then reports ``focus_lost``."""

    def __init__(self, runtime: Any):
        self._rt = runtime
        self._version = 0

    # ── validity ────────────────────────────────────────────────────────
    @staticmethod
    def _focus_generation() -> int:
        session = active_session()
        return session.generation if session is not None else 0

    def _validity(self) -> tuple[int, int]:
        return self._focus_generation(), self._version

    def is_current(self, observation: Observation) -> bool:
        """No input, focus change or unseen work since ``observation`` was taken. True says
        only that nothing was recorded, not that the picture is unchanged."""
        return observation.validity is not None and bool(observation.validity == self._validity())

    def invalidate(self) -> None:
        """Something L1 cannot see may have changed the screen (a nested call, an interruption)."""
        self._version += 1

    def _send(self, send: Callable[[], Any], *, held: bool = False, basis: Observation | None = None) -> Command:
        if self.stopped:
            raise TaskStopped(STOPPED)
        if basis is not None and not self.is_current(basis):
            return STALE  # aimed from a picture that no longer holds: nothing goes out
        generation = self._focus_generation()
        try:
            succeeded = bool(send())
        finally:
            # Sent, refused midway or raised: whatever happened, look again before trusting a picture.
            self._version += 1
        focus_lost = self._focus_generation() != generation
        state = Sent.SENT if succeeded else Sent.UNCERTAIN
        return Command(state, released=(succeeded or None) if held else None, focus_lost=focus_lost)

    # ── observation ─────────────────────────────────────────────────────
    @property
    def stopped(self) -> bool:
        return bool(self._rt.stopped)

    def observe(self) -> Observation:
        frame = self._rt.capture()  # waits out a pause or focus loss first, so read validity after it
        viewport = getattr(self._rt, "frame_viewport", None)
        scales = (viewport.horizontal_scale, viewport.vertical_scale) if isinstance(viewport, GameViewport) else (1.0, 1.0)
        return Observation(frame, scales, validity=self._validity())

    # ── commands ────────────────────────────────────────────────────────
    def click(self, x: int, y: int, *, post_delay: float = 0.45, basis: Observation | None = None) -> Command:
        return self._send(lambda: self._rt.click(x, y, post_delay=post_delay), basis=basis)

    def click_repeat(self, x: int, y: int, *, times: int, interval: float = REPEAT_INTERVAL,
                     basis: Observation | None = None) -> Command:
        """``times`` clicks at one point, each followed by ``interval`` (``BasicOps.click_repeat``).
        The stop and ``basis`` are checked before the first click; a stop between clicks raises
        ``TaskStopped`` (the clicks before it may have landed). A refused click or a focus change
        ends the run early, and the run is then uncertain."""
        if self.stopped:
            raise TaskStopped(STOPPED)
        if basis is not None and not self.is_current(basis):
            return STALE  # aimed from a picture that no longer holds: nothing goes out
        if times <= 0:
            return NOT_SENT
        def tap() -> Any:  # the runtime's answer for one click, true when it went out
            return self._rt.click(x, y, post_delay=interval)

        generation = self._focus_generation()
        sent = 0
        try:
            for index in range(times):
                if index and self.stopped:
                    raise TaskStopped(STOPPED)
                if not tap():
                    break
                sent += 1
                if self._focus_generation() != generation:
                    break  # the game may have seen only some of them, or none: stop and look
        finally:
            self._version += 1
        focus_lost = self._focus_generation() != generation
        state = Sent.SENT if sent == times and not focus_lost else Sent.UNCERTAIN
        return Command(state, focus_lost=focus_lost)

    def click_panel(self, x: int, y: int, *, post_delay: float = 0.45,
                    basis: Observation | None = None) -> Command:
        """A hard-coded point in the centred 16:9 panel band (``game_view.click_panel``)."""
        from maapetit.agent.game_view import click_panel

        return self._send(lambda: click_panel(self._rt, x, y, post_delay=post_delay), basis=basis)

    def press(self, key: int | str, *, post_delay: float = 0.08) -> Command:
        return self._send(lambda: self._rt.press_key(key, post_delay=post_delay))

    def _native(self, x: int, y: int, *, wheel: int = 0, basis: Observation | None = None) -> Command:
        """Foreground Win32 click or wheel with a borrowed cursor; the retry path.

        The Linux and macOS controllers already send everything to the foreground, so there is no
        second path to retry with: not sent (a stop and a stale ``basis`` still come first)."""
        if not WINDOWS and not self.stopped and (basis is None or self.is_current(basis)):
            return NOT_SENT
        return self._send(lambda: native_input(self._rt, x, y, wheel=wheel), basis=basis)

    def native_click(self, x: int, y: int, *, basis: Observation | None = None) -> Command:
        return self._native(x, y, basis=basis)

    def wheel(self, x: int, y: int, *, dy: int, ticks: int, basis: Observation | None = None) -> Command:
        return self._send(lambda: self._rt.scroll(x, y, dy=dy, steps=ticks, step_interval=0.04, post_delay=0.23),
                          basis=basis)

    def native_wheel(self, x: int, y: int, *, delta: int, basis: Observation | None = None) -> Command:
        return self._native(x, y, wheel=delta, basis=basis)

    def drag(self, start: tuple[int, int], end: tuple[int, int], *, duration_ms: int,
             end_hold_ms: int = 0, post_delay: float = 0.22, basis: Observation | None = None) -> Command:
        swipe = getattr(self._rt, "swipe", None)
        if not callable(swipe):
            return NOT_SENT
        return self._send(lambda: swipe(*start, *end, duration_ms=duration_ms, end_hold_ms=end_hold_ms,
                                        post_delay=post_delay), held=True, basis=basis)

    @property
    def can_move(self) -> bool:
        """Whether the foreground cursor can be moved without a click (never in background input)."""
        return callable(getattr(self._rt, "move", None)) and not getattr(self._rt, "allow_background", False)

    def move(self, x: int, y: int, *, basis: Observation | None = None) -> Command:
        if not self.can_move:
            return NOT_SENT
        return self._send(lambda: self._rt.move(x, y), basis=basis)

    def wait(self, seconds: float) -> None:
        self._rt.sleep(seconds)

    def now(self) -> float:
        """The task clock: pauses with the task (``task_control.task_time``)."""
        from maapetit.agent.task_control import task_time

        return task_time.monotonic()

    # ── operators and side outputs ──────────────────────────────────────
    def read(self, image: Frame, roi: tuple[int, int, int, int], *, zoom: float = 1.0,
             width_scale: float = 1.0, min_score: float = 0.75, anchor: str = "world") -> list[TextHit]:
        """OCR one region. ``zoom`` enlarges the crop first, as ``_ExploreSession.enlarged_text`` does.

        ``anchor="auto"`` reads a reference ROI the way ``Runtime.ocr`` does by default
        (panel, HUD and world placements together); detected boxes stay ``"world"``."""
        left, top, sx, sy = 0, 0, 1.0, 1.0
        if zoom != 1.0:
            x, y, w, h = roi
            left, top, sx, sy = x, y, zoom * width_scale, zoom
            crop = image[y:y + h, x:x + w]
            if crop.size == 0:
                return []
            image = cv2.resize(crop, None, fx=zoom * width_scale, fy=zoom, interpolation=cv2.INTER_CUBIC)
            roi = (0, 0, image.shape[1], image.shape[0])
        hits = ocr_roi(self._rt.ocr, frame=image, roi=roi, anchor="world" if zoom != 1.0 else anchor)

        def place(hit: Any) -> tuple[int, int, int, int] | None:
            box = getattr(hit, "box", None)
            if not isinstance(box, (tuple, list)) or len(box) != 4:
                return None
            bx, by, bw, bh = box
            return round(left + bx / sx), round(top + by / sy), round(bw / sx), round(bh / sy)

        scored = ((str(hit.text), float(getattr(hit, "score", 1.0)), place(hit)) for hit in hits)
        return [TextHit(text, score, box) for text, score, box in scored if score >= min_score]

    def account_key(self, observation: Observation) -> str | None:
        from maapetit.agent.fishing_stats import detect_account_key

        return detect_account_key(self._rt, observation.frame)

    def log(self, text: str) -> None:
        self._rt.log(text)

    def diagnostic(self, category: str, reason: str, observation: Observation, details: dict[str, Any]) -> None:
        """Keep a UID-masked failure picture with its details (``Runtime.diagnostic``)."""
        record = getattr(self._rt, "diagnostic", None)
        if callable(record):
            record(category, reason, image=observation.frame, details=details)

    def save_screenshot(self, observation: Observation, path: Path, *, mask_uid: bool = True) -> None:
        """Save the unscaled game picture behind ``observation`` (a fresh capture when the
        controller has none), with the UID masked unless ``mask_uid`` is false."""
        from maapetit.agent.daily.runtime import capture_original_frame
        from maapetit.agent.diagnostics import save_image

        picture = capture_original_frame(getattr(self._rt, "controller", None), observation.frame)
        if picture is None and not self.stopped:
            picture = self._rt.capture()
        if picture is not None and not self.stopped:
            save_image(path, picture, full_frame=mask_uid)

    @contextmanager
    def overlay(self) -> Generator[Callable[..., None], None, None]:
        """Floating progress next to the game window: ``show(text, images=())`` (Windows only)."""
        from .overlay import picture_overlay

        with picture_overlay(self._rt) as show:
            yield show


_KEYMASK_LOGICAL_NAMES: tuple[tuple[str, str], ...] = (
    ("W", "forward"),
    ("A", "left"),
    ("S", "backward"),
    ("D", "right"),
    ("SHIFT", "toggle_run"),
    ("CTRL", "slow_walk"),
    ("SPACE", "jump"),
    ("M", "map"),
    ("ESC", "phone"),
)


class RuntimeNavInput:
    """L1 ``NavInputLease`` 的实机适配器：通过 ``Runtime`` + ``ForegroundInput`` + ``GameKeys`` 下发键鼠。"""

    def __init__(self, runtime: Any, *, profile: Any | None = None) -> None:
        from maapetit.agent.navigation.controller import ForegroundInput
        from maapetit.agent.navigation.map_session import MapViewSession
        from maapetit.agent.navigation.v2_contracts import KeyMask, ScreenMetricProfile16x9

        self._rt = runtime
        self._profile = profile if isinstance(profile, ScreenMetricProfile16x9) else ScreenMetricProfile16x9()
        self._input = ForegroundInput(
            runtime.controller,
            lambda: bool(runtime.stopped),
            bindings=getattr(runtime, "game_keys", None),
        )
        self._map_session = MapViewSession(recover_phone=True)
        self._held: set[KeyMask] = set()
        self._in_flight: int = 0
        self._release_fault: bool = False
        self._focus_gen: int = self._current_focus_gen()
        self._focus_lost = False
        self._keymask_enum = KeyMask

    @staticmethod
    def _current_focus_gen() -> int:
        session = active_session()
        return session.generation if session is not None else 0

    @property
    def stopped(self) -> bool:
        return bool(self._rt.stopped)

    @property
    def profile(self) -> Any:
        return self._profile

    @property
    def focus_lost(self) -> bool:
        # Losing focus invalidates this route, even if the game regains it
        # between checking a capture and releasing the keys.
        if not self._focus_lost:
            self._focus_lost = self._current_focus_gen() != self._focus_gen or bool(
                self._held and not self._input.poll_input_focus()
            )
        return self._focus_lost

    def capture_frame(self) -> Frame | None:
        if self.stopped:
            raise TaskStopped(STOPPED)
        return self._rt.capture()

    def capture_motion_frame(self, deadline_ms: int) -> Frame | None:
        """Never wait on a stale capture job or retry with a movement key down."""
        if time.perf_counter_ns() // 1_000_000 >= deadline_ms or self.stopped or self.focus_lost:
            return None
        job = self._rt.controller.post_screencap()
        while not job.done:
            remaining = deadline_ms - time.perf_counter_ns() // 1_000_000
            if remaining <= 0 or self.stopped or self.focus_lost:
                return None
            self.wait_slice(min(5, remaining) / 1000)
        if not job.succeeded or time.perf_counter_ns() // 1_000_000 >= deadline_ms:
            return None
        frame = self._rt.controller.cached_image
        if frame is None or not frame.size:
            return None
        session = active_session()
        if session is not None:
            viewport, valid = session.parse_frame(frame)
        else:
            viewport, valid = parse_game_frame(frame, self._rt.display_profile)
        normalized = viewport.normalize(valid)
        if session is not None:
            session.evidence.remember_frame(normalized, session.generation)
        video_annotations.publish("keys", ((0, key) for key in sorted(self._input.held)))
        return normalized

    def _resolve_binding(self, mask_flag: Any) -> Any | None:
        bindings = getattr(self._input, "bindings", None) or {}
        for attr_name, logical_name in _KEYMASK_LOGICAL_NAMES:
            if mask_flag == getattr(self._keymask_enum, attr_name):
                return bindings.get(logical_name)
        return None

    def _iter_flags(self, keys: Any) -> list[Any]:
        out: list[Any] = []
        for attr_name, _ in _KEYMASK_LOGICAL_NAMES:
            flag = getattr(self._keymask_enum, attr_name)
            if keys & flag:
                out.append(flag)
        return out

    def key_down_mask(self, keys: Any) -> bool:
        if self.stopped:
            raise TaskStopped(STOPPED)
        if self.focus_lost:
            return False
        self._in_flight += 1
        pressed_now: list[Any] = []
        try:
            # 失焦时底层 ForegroundInput.release() 可能已清空 held，先同步本地缓存避免漏发按键
            live_held = getattr(self._input, "held", None)
            if isinstance(live_held, set):
                for flag in list(self._held):
                    b = self._resolve_binding(flag)
                    if b is None or (b.kind == "key" and b.code not in live_held):
                        self._held.discard(flag)
            for flag in self._iter_flags(keys):
                if flag in self._held:
                    continue
                bind = self._resolve_binding(flag)
                if bind is None:
                    for previous in pressed_now:
                        self._force_release_flag(previous)
                    return False
                pressed_now.append(flag)
                self._input._down(bind)
                self._held.add(flag)
            return True
        except Exception:
            for flag in pressed_now:
                self._force_release_flag(flag)
            raise
        finally:
            self._in_flight = max(0, self._in_flight - 1)

    def _force_release_flag(self, flag: Any) -> bool:
        """绕过 ForegroundInput.check() 无阻塞强释放单键/鼠标键（停止与失焦时均安全）。"""
        bind = self._resolve_binding(flag)
        if bind is None:
            self._held.discard(flag)
            return True
        try:
            if bind.kind == "mouse":
                self._input.release_mouse(bind.code)
            else:
                self._input.release_key(bind.code, strict=True)
            self._held.discard(flag)
            return True
        except TaskStopped:
            raise
        except Exception:
            return False

    def key_up_mask(self, keys: Any) -> bool:
        self._in_flight += 1
        try:
            ok = True
            for flag in self._iter_flags(keys):
                if not self._force_release_flag(flag):
                    ok = False
            return ok
        finally:
            self._in_flight = max(0, self._in_flight - 1)

    def tap_key_mask(self, keys: Any, hold_ms: float = 55.0) -> bool:
        start = time.perf_counter()
        try:
            pressed = self.key_down_mask(keys)
            if pressed:
                self.wait_slice(max(0.01, float(hold_ms) / 1000.0) - (time.perf_counter() - start))
        finally:
            released = self.key_up_mask(keys)
        return pressed and released and not self.focus_lost

    def send_relative_camera(self, dx: int, dy: int = 0) -> bool:
        from maapetit.agent.navigation.controller import relative_camera

        if self.stopped:
            raise TaskStopped(STOPPED)
        if self.focus_lost:
            return False
        self._in_flight += 1
        try:
            return bool(relative_camera(self._rt.controller, int(dx), int(dy)))
        except TaskStopped:
            raise
        except Exception:
            return False
        finally:
            self._in_flight = max(0, self._in_flight - 1)

    def tap_point_16x9(self, x_1280: int, y_720: int, *, post_delay: float = 0.25) -> bool:
        if self.stopped:
            raise TaskStopped(STOPPED)
        if self.focus_lost:
            return False
        self._in_flight += 1
        try:
            res = self._rt.click(int(x_1280), int(y_720), post_delay=float(post_delay))
            return res is True
        finally:
            self._in_flight = max(0, self._in_flight - 1)

    def read_ocr_16x9(self, roi_1280: tuple[int, int, int, int]) -> str:
        frame = self.capture_frame()
        if frame is None:
            return ""
        hits = ocr_roi(self._rt.ocr, frame=frame, roi=roi_1280, anchor="world")
        return " ".join(str(getattr(h, "text", "")) for h in hits if getattr(h, "text", ""))

    def wait_slice(self, seconds: float) -> None:
        deadline = time.perf_counter() + max(0.0, float(seconds))
        while (rem := deadline - time.perf_counter()) > 0:
            if self.stopped:
                raise TaskStopped(STOPPED)
            if self._held:
                # The task clock can pause until refocus. A held key must
                # instead be released on loss, even during a short tap.
                if self.focus_lost:
                    return
                time.sleep(min(0.02, rem))
            else:
                self._rt.sleep(min(0.05, rem))

    def set_calibration(self, deg_per_mouse_px: float) -> None:
        from dataclasses import replace

        if 0.02 <= float(deg_per_mouse_px) <= 0.45:
            self._profile = replace(self._profile, deg_per_mouse_px=float(deg_per_mouse_px))

    def read_ownership(self) -> Any:
        from .nav_input import OwnershipSnapshot

        live_keys = len(getattr(self._input, "held", ()))
        live_buttons = len(getattr(self._input, "buttons", ()))
        if live_keys == 0:
            self._held.clear()
        return OwnershipSnapshot(
            owned_keys=max(len(self._held), live_keys),
            owned_buttons=live_buttons,
            in_flight=self._in_flight,
            release_fault=self._release_fault,
        )

    def release_all(self) -> Any:
        from .nav_input import OwnershipSnapshot

        fault = False
        for flag in list(self._held):
            if not self._force_release_flag(flag):
                fault = True
        try:
            self._input.release()
        except Exception:
            fault = True
        live_keys = len(getattr(self._input, "held", ()))
        live_buttons = len(getattr(self._input, "buttons", ()))
        self._release_fault = fault or live_keys != 0 or live_buttons != 0
        return OwnershipSnapshot(
            owned_keys=max(len(self._held), live_keys),
            owned_buttons=live_buttons,
            in_flight=self._in_flight,
            release_fault=self._release_fault,
        )

    def log(self, message: str) -> None:
        self._rt.log(message)

    def locate_on_map(
        self,
        pano_cache: Any,
        h_rect: Any,
        *,
        self_name: str = "",
        planet_name: str = "",
        predicted_xy: tuple[float, float] | None = None,
        search_hint: tuple[float, float] | None = None,
        coord_mapper: Any = None,
    ) -> Any | None:
        from maapetit.agent.navigation.pose_fusion import reprobe_player_on_map

        from maapetit.agent.navigation.v2_contracts import NavPlanError

        misses: list[str] = []
        eff_r, eff_c, zoom_modes = pano_cache.reprobe_profile(4, 4)
        ctx = getattr(self._rt, "context", None) or getattr(self._rt, "_context", None)
        for zmode in zoom_modes:
            if self.stopped:
                raise TaskStopped(STOPPED)
            anc = reprobe_player_on_map(
                self._rt,
                pano_cache,
                h_rect,
                predicted_xy=predicted_xy,
                search_hint=search_hint,
                self_name=self_name or None,
                planet_name=planet_name or None,
                grid_rows=eff_r,
                grid_cols=eff_c,
                map_session=self._map_session,
                zoom_mode=zmode,
                coord_mapper=coord_mapper,
                context=ctx,
                on_miss=misses.append,
            )
            if anc is not None:
                return anc
        if self.stopped:
            raise TaskStopped(STOPPED)
        if misses and pano_cache.uses_max_zoom:
            reason = misses[-1]
            if reason.startswith("timeout_"):
                raise NavPlanError("LocateTimeout" + reason.removeprefix("timeout_").title())
            code = {
                "player_changed": "PlayerChanged", "view_changed": "MapViewChanged",
                "max_unconfirmed": "MapZoomFailed", "min_unconfirmed": "MapZoomFailed",
                "zoom_changed": "MapZoomFailed", "map_closed": "MapViewChanged",
                "input_rejected": "MapInputRejected", "entry_failed": "MapViewChanged",
            }.get(reason, "PlayerNotFound")
            raise NavPlanError(code)
        return None


def patrol_inputs(context: Any):
    """Build both leases over the same game's Runtime and logical bindings."""
    from maapetit.agent.daily.runtime import Runtime
    from .patrol_controls import PatrolControls

    runtime = Runtime(context)
    return RuntimeNavInput(runtime), PatrolControls(runtime)


def runtime_nav_input(context: Any, *, profile: Any | None = None) -> RuntimeNavInput:
    """导航 V2 L1 输入适配器工厂（仅由 ``maapetit.agent.next.wiring`` 调用）。"""
    from maapetit.agent.daily.runtime import Runtime

    return RuntimeNavInput(Runtime(context), profile=profile)
