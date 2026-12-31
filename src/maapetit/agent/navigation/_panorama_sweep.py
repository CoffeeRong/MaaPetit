"""2D 全岛 `M` 地图自适应四边见海蛇形扫图、边角防早停与外露边缘陆地覆盖统计。"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol

import cv2
import numpy as np

from maapetit.agent.diagnostics import diagnostic_image
from maapetit.agent.img_types import Frame, MaskBool
from ._panorama_planar import GridAlignmentError
from ._panorama_south import SouthEdge
from ._panorama_water import SeaModel, open_water
from .bundle_stitcher import extract_features, match_overlap
from .map_rectify import build_rectify_valid_mask, rectify_map_tile
from .map_zoom import at_zoom, zoom_fraction
from .stitch import StitchConflict

_STOP_REASON_ZH: dict[str, str] = {
    "ocean_reached": "见海",
    "physical_edge": "物理尽头",
    "max_rows_limit": "达行上限",
    "aborted": "中止",
    "fixed_grid": "固定网格",
}
_SIDE_ZH: tuple[tuple[str, str], ...] = (("top", "北"), ("bottom", "南"), ("left", "西"), ("right", "东"))


def _border(strip: Frame, side: str, band_px: int) -> Frame:
    """第一维沿边，第二维从外缘向内，统一去掉两像素的黑边噪声。"""
    if getattr(strip, "ndim", 0) == 3 and strip.shape[2] >= 3 and min(strip.shape[:2]) >= 16:
        if side in ("top", "bottom"):
            strip = strip.transpose(1, 0, 2)
        if side in ("right", "bottom"):
            strip = strip[:, ::-1]
        if side in ("top", "bottom", "left", "right"):
            h, w = strip.shape[:2]
            pad = 2 if min(h, w) >= 32 else 0
            return strip[pad:h-pad, pad:pad + max(4, min(band_px, min(h, w)//3)), :3]
    return np.empty((0, 0, 3), dtype=np.uint8)


def _land_share(band: Frame, water: MaskBool) -> float:
    valid = np.max(band, axis=2) > 8
    n = np.count_nonzero(valid)
    return float(np.count_nonzero(valid & ~water)) / n if n >= 32 else 0.


def border_land_ratio(
    strip_bgr: Frame, side: str, *, band_px: int = 28, continuous_shore: bool = False,
    model: SeaModel | None = None,
) -> float:
    """计算视口外边沿有效非黑像素中的非海洋陆地占比。"""
    roi = _border(strip_bgr, side, band_px)
    return _land_share(roi, open_water(roi, model=model, continuous_shore=continuous_shore)) if roi.size else 0.


def _shadow_at_turn(
    previous: Frame, current: Frame, side: str, band_px: int, step_y: int, threshold: float,
    model: SeaModel | None = None,
) -> bool:
    """只在同侧换行后核实暗青海面，防止暗角多扫一小步造成整行折返错列。"""
    if previous.shape != current.shape or border_land_ratio(previous, side, band_px=band_px, model=model) >= threshold:
        return False
    rim = _border(current, side, 4 * band_px)
    if not rim.size or rim.shape[1] < band_px:
        return False
    sea = open_water(rim, model=model, shadow=True)
    if _land_share(rim[:, :band_px], sea[:, :band_px]) >= threshold:
        return False
    # 实测换行距离和横漂。近乎静止、匹配不足或侧向漂离原海面时，继续向外扫描。
    dx, dy, score = match_overlap(
        extract_features(previous), extract_features(current),
        (-band_px, band_px, 6, round(step_y * 1.25)), prefer_consistent_patches=True,
    )
    if score < .63 or abs(dx) > band_px / 2 or not .5 * step_y < dy < 1.25 * step_y:
        return False
    overlap = len(sea) - round(dy)
    lateral = round(dx) if side == "left" else -round(dx)
    width = band_px - abs(lateral)
    if overlap < band_px or width <= 0:
        return False
    before = open_water(_border(previous, side, band_px), model=model)
    old_x, new_x = max(0, lateral), max(0, -lateral)
    common = before[-overlap:, old_x:old_x+width] & sea[:overlap, new_x:new_x+width]
    return float(common.mean()) >= 1. - threshold


def cropped_border_ratios(
    pano: Frame, rows: int, cols: int, scale: float, *, model: SeaModel | None = None,
) -> dict[str, float]:
    """沿完整边缘识别连通海面，再按段取最大陆地占比，防止分段切断浅海或平均掉缺口。"""
    ratios: dict[str, float] = {}
    for side, _ in _SIDE_ZH:
        band = _border(pano, side, round(28 * scale))
        if not band.size:
            ratios[side] = 0.
            continue
        water = open_water(band, model=model, continuous_shore=True)
        if model is not None:
            water |= model.connected_shallows(band)
        parts = cols if side in ("top", "bottom") else rows
        ratios[side] = round(max(
            _land_share(region, sea) for region, sea in zip(np.array_split(band, parts), np.array_split(water, parts))
        ), 4)
    return ratios


def compute_outer_border_land_ratios(
    tiles: Sequence[Frame],
    grid_coords: Sequence[tuple[int, int]],
    crop_fn: Callable[[Frame], Frame],
    *,
    band_px: int = 28,
    planar: bool = False,
    model: SeaModel | None = None,
) -> dict[str, float]:
    """按每行最左/最右与每列最上/最下的真实外露瓦片统计四边最大陆地占比。

    普通网格按列检查阶梯缺口。平面扫图同一行共享纵向位置，折返补帧仅在中间行
    出现时不属于南北两端，最终覆盖另按完整裁切矩形复核。
    """
    n = min(len(tiles), len(grid_coords))
    if n <= 0:
        return {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
    row_min_c: dict[int, tuple[int, int]] = {}
    row_max_c: dict[int, tuple[int, int]] = {}
    col_min_r: dict[int, tuple[int, int]] = {}
    col_max_r: dict[int, tuple[int, int]] = {}
    for i in range(n):
        r, c = int(grid_coords[i][0]), int(grid_coords[i][1])
        if r not in row_min_c or c < row_min_c[r][0]:
            row_min_c[r] = (c, i)
        if r not in row_max_c or c > row_max_c[r][0]:
            row_max_c[r] = (c, i)
        if c not in col_min_r or r < col_min_r[c][0]:
            col_min_r[c] = (r, i)
        if c not in col_max_r or r > col_max_r[c][0]:
            col_max_r[c] = (r, i)

    strip_cache: dict[int, Frame] = {}

    def _ratio(idx: int, side: str) -> float:
        st = strip_cache.get(idx)
        if st is None:
            st = crop_fn(tiles[idx])
            strip_cache[idx] = st
        return border_land_ratio(st, side, band_px=band_px, model=model)

    north, south = min(row_min_c), max(row_max_c)
    return {
        "top": round(max(_ratio(i, "top") for r, i in col_min_r.values() if not planar or r == north), 4),
        "bottom": round(max(_ratio(i, "bottom") for r, i in col_max_r.values() if not planar or r == south), 4),
        "left": round(max((_ratio(i, "left") for _, i in row_min_c.values()), default=0.0), 4),
        "right": round(max((_ratio(i, "right") for _, i in row_max_c.values()), default=0.0), 4),
    }


def format_coverage_summary(meta: dict[str, Any], *, thresh: float = 0.12) -> str:
    """将 `border_land_ratios` 与 `south_stop_reason` 格式化为简洁中文覆盖状态。"""
    ratios = meta.get("border_land_ratios")
    if not isinstance(ratios, dict) or not ratios:
        return ""
    s_reason = str(meta.get("south_stop_reason") or "")
    missing: list[str] = []
    for key, label in _SIDE_ZH:
        val = float(ratios.get(key, 0.0) or 0.0)
        if val >= float(thresh):
            if key == "bottom" and s_reason in _STOP_REASON_ZH and s_reason != "ocean_reached":
                missing.append(f"{label}({val:.2f},{_STOP_REASON_ZH[s_reason]})")
            else:
                missing.append(f"{label}({val:.2f})")
    return "覆盖=四边见海" if not missing else ("未见海=" + "、".join(missing))


class ScanFrameReader:
    """Read a visible, zoom-verified view. Never move the camera here."""

    def __init__(
        self, runtime: Any, visible: Callable[[Frame], bool], *, max_zoom_scale: float | None = None,
    ) -> None:
        self._runtime = runtime
        self._visible = visible
        self._max_zoom_scale = max_zoom_scale
        self.failure = ""

    def accept(self, frame: Frame | None) -> bool:
        self.failure = ""
        if self._runtime.stopped or getattr(self._runtime, "focus_lost", False) is True:
            self.failure = "扫图停止或游戏失去焦点"
        elif frame is None:
            self.failure = "未收到地图画面"
        elif not self._visible(frame):
            self.failure = "地图界面已不可见"
        elif self._max_zoom_scale is not None:
            fraction = zoom_fraction(frame, self._max_zoom_scale)
            if not at_zoom(fraction, "max"):
                self.failure = "未读到缩放条" if fraction is None else f"缩放条位置为 {fraction:.0%}，未保持最大倍率"
        return not self.failure

    def read(self) -> Frame | None:
        # Read-only retries. A second swipe here would skip a row or column.
        for attempt in range(3 if self._max_zoom_scale is not None else 1):
            if self._runtime.stopped or getattr(self._runtime, "focus_lost", False) is True:
                break
            if attempt and callable(wait := getattr(self._runtime, "sleep", None)):
                wait(.12)
                if self._runtime.stopped:
                    break
            frame = self._runtime.capture()
            if self._runtime.stopped:
                break
            if self.accept(frame) and not self._runtime.stopped:
                return frame
        return None


def _stationary(a: Frame, b: Frame) -> bool:
    if a.shape != b.shape:
        return False
    diff = cv2.absdiff(a[::2, ::2], b[::2, ::2])
    return bool(diff.mean() < 2.5 and np.mean(diff > 18) < .02)


class ScanObserver(Protocol):
    def captured(self, row: int, col: int) -> None: ...
    def recapture(self, row: int, col: int) -> None: ...
    def stitching(self) -> None: ...
    def conflict(self, issue: StitchConflict) -> None: ...


class TileReview:
    """Check adjacent raw views before leaving the current grid coordinate."""

    def __init__(
        self, runtime: Any, crop: Callable[[Frame], Frame], capture: Callable[[], Frame | None],
        *, horizontal_scale: float = 1., observer: ScanObserver | None = None,
        rect: Frame | None = None, row_step: int = 160,
    ):
        self._runtime = runtime
        self._observer = observer
        self._crop = crop
        self._capture = capture
        self._horizontal_scale = horizontal_scale
        self._rect = rect
        self._row_step = row_step
        self._retries = 0
        self._accepted = 0
        self._originals: dict[int, Frame] = {}

    def remember_original(self, index: int, frame: Frame) -> None:
        # The final column numbers may change when a return view is added.
        self._originals[index] = frame

    def stitch(
        self, strips: list[Frame], south: SouthEdge | None,
        render: Callable[[list[Frame], SouthEdge | None], tuple[Frame, dict[str, Any]]],
    ) -> tuple[Frame, dict[str, Any], SouthEdge | None]:
        """Compare complete solutions only when a local replacement was proposed."""
        if not self._originals:
            return (*render(strips, south), south)
        originals = strips.copy()
        for i, frame in self._originals.items():
            originals[i] = self._crop(frame).copy()
        tails = south.with_originals(self._originals) if south else None
        try:
            base, meta = render(originals, tails)
        except GridAlignmentError:
            # A failed original still requires a complete passing solution.
            return (*render(strips, south), south)
        if not self._active():
            raise GridAlignmentError("补扫全局复核已中止")
        try:
            image, candidate = render(strips, south)
            old, new = meta["stitch_quality"], candidate["stitch_quality"]
            if (candidate["valid_edge_count"] >= meta["valid_edge_count"]
                    and all(a >= b for a, b in zip(new["row_support"], old["row_support"], strict=True))
                    and new["residual_median_px"] <= old["residual_median_px"]
                    and new["residual_max_px"] <= old["residual_max_px"]
                    and new["retained"] >= old["retained"]
                    and image.shape[0] >= base.shape[0] and image.shape[1] >= base.shape[1]):
                self._runtime.log(f"补扫全局复核通过，采用 {len(self._originals)} 张候选。")
                return image, candidate, south
        except GridAlignmentError as exc:
            self._runtime.log(f"补扫候选未通过配准：{exc}")
        self._runtime.log(f"补扫全局质量未通过，恢复 {len(self._originals)} 张原帧。")
        strips[:] = originals
        self._accepted = 0
        return base, meta, tails

    def summary(self) -> dict[str, int]:
        return {"recaptures": self._retries, "replaced": self._accepted}

    def _active(self) -> bool:
        return not self._runtime.stopped and getattr(self._runtime, "focus_lost", False) is not True

    def drag(
        self, start: Frame, gesture: tuple[int, int, int, int], duration: int, delay: float,
    ) -> Frame | None:
        # Runtime.swipe releases the contact in its finally block. A failed
        # receipt can still mean that a partial or complete pan took place.
        for attempt in range(3):
            if not self._active():
                return None
            if self._runtime.swipe(*gesture, duration_ms=duration, post_delay=delay) is not False:
                return self._capture() if self._active() else None
            if attempt == 2 or not self._active():
                return None
            ready = getattr(self._runtime, "map_input_ready", None)
            if not callable(ready) or not ready():
                return None
            ref = self._crop(start)
            if extract_features(ref).std() < 2.:
                return None
            for pause in (delay, .12):
                self._runtime.sleep(pause)
                anchor = self._capture() if self._active() and ready() else None
                if anchor is None or not self._active() or not _stationary(ref, self._crop(anchor)):
                    return None
            self._runtime.log(f"拖动未完成，已复核前台、倍率和原视口，重试 {attempt+1}/2。")
            if not ready():
                return None
        return None

    def select(
        self, before: Frame, current: Frame, step: tuple[int, int], cell: tuple[int, int], above: Frame | None = None,
    ) -> Frame | None:
        if self._retries >= 24:
            return current
        base, view = self._crop(before), self._crop(current)
        if view.shape != base.shape:
            return None
        dx, dy = step
        # The gesture is in normalized HUD pixels. Both cropped tiles are
        # already in the natural aspect ratio used by the grid solver.
        dx = round(dx / self._horizontal_scale)
        # Use the overlap direction, including westbound rows. A short last
        # step against an edge is valid. Do not chase textureless ocean.
        if min(view.shape[:2]) < 120:
            return current
        ref = extract_features(base)
        if ref.std() < 2.:
            return current
        bounds = (6, round(abs(dx)*1.25), -18, 18) if dx else (-24, 24, 6, round(abs(dy)*1.25))

        def assess(strip: Frame) -> tuple[float, float]:
            features = extract_features(strip)
            left, right = (features, ref) if dx < 0 or dy < 0 else (ref, features)
            _, _, score = match_overlap(left, right, bounds, prefer_consistent_patches=True)
            # A blurred shoreline can still correlate very well. Check for
            # real, fine edges independently of low-frequency scene structure.
            gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
            detail = cv2.absdiff(gray, cv2.GaussianBlur(gray, (7, 7), 1.5))
            return score, float(detail.std())

        score, sharpness = assess(view)
        if score >= .60 and sharpness >= .45:
            return current

        def vertical(strip: Frame) -> float:
            if above is None or above.shape != strip.shape:
                return 0.
            h, w = strip.shape[:2]
            valid = None
            upper = above
            if self._rect is not None:
                upper = rectify_map_tile(above, self._rect)
                strip = rectify_map_tile(strip, self._rect)
                valid = build_rectify_valid_mask(w, h, self._rect)
            side = min(round(.35 * abs(dx)), w // 4)
            _, shift, support = match_overlap(
                extract_features(upper), extract_features(strip),
                (-side, side, 6, min(round(1.25 * self._row_step), h - 88)),
                prefer_consistent_patches=True, valid_mask=valid,
            )
            return support if shift >= .7 * self._row_step else 0.

        support = vertical(view)
        # A sharp tile is already independently constrained by the preceding
        # row. Repeating the same view adds no baseline to a disputed horizontal
        # edge. Only the complete graph may decide whether that edge survives.
        if sharpness >= .45 and support >= .6:
            self._runtime.log(f"瓦片 {cell} 双边复核，横向 {score:.3f}，上邻 {support:.3f}，保留原帧交全局核验。")
            return current
        best, initial = current, score
        settled = False
        candidate = view
        for _ in range(min(2, 24 - self._retries)):
            if not self._active():
                return None
            if self._observer:
                self._observer.recapture(*cell)
            self._runtime.sleep(.15)
            fresh = self._capture() if self._active() else None
            if fresh is None or not self._active():
                return None
            self._retries += 1
            candidate = self._crop(fresh)
            if candidate.shape != view.shape:
                return None
            settled = _stationary(view, candidate)
            if not settled:
                # A settling frame can be blurred. Confirm the new view
                # before allowing it to replace the one at this coordinate.
                view = candidate
                continue
            if np.array_equal(candidate, self._crop(best)):
                # This confirms stability, not another vote for the same seam.
                break
            quality, contrast = assess(candidate)
            clearer = sharpness < .45 and contrast >= sharpness*1.5 and quality >= score-.06
            if (quality >= .60 and contrast >= .45 and (quality > score + .025 or clearer)
                    and (not support or vertical(candidate) >= support - .01)):
                best, score = fresh, quality
                self._accepted += 1
                break
            if _stationary(candidate, self._crop(best)):
                break
        if not settled or not _stationary(candidate, self._crop(best)):
            self._runtime.log(f"瓦片 {cell} 补扫未能确认稳定视口，停止扫图。")
            return None
        self._runtime.log(f"低置信瓦片 {cell} 原位补扫，原始清晰度 {sharpness:.2f}，重叠分 {initial:.3f} → {score:.3f}，"
                          + ("已保留候选，待全局复核。" if best is not current else "保留原帧，交由全局拼接核验。"))
        return best


def sweep_2d_grid_adaptive(
    runtime: Any,
    initial_cur: Frame,
    *,
    rows: int,
    cols: int,
    anchor_nw: bool,
    half_h: int,
    half_v: int,
    max_rows: int = 12,
    max_cols: int = 8,
    crop_fn: Callable[[Frame], Frame],
    capture: Callable[[], Frame | None],
    unchanged_fn: Callable[[Frame, Frame], bool],
    land_thresh: float = 0.12,
    corner_retry_thresh: float = 0.14,
    keep_strips: bool = False,
    settle_ms: int = 280,
    model: SeaModel | None = None,
    observe_tile: Callable[[int, int, Frame], None] | None = None,
    keep_return: Callable[[Frame, Frame, int], bool] | None = None,
    review: TileReview | None = None,
    observer: ScanObserver | None = None,
    band_px: int = 28,
) -> tuple[list[Frame], list[tuple[int, int] | None], list[tuple[int, int]], int, int, int, str]:
    """全岛自适应蛇形扫图：每行东西扫至见海或尽头，南向循环换行至整行见海或中段触底。

    返回 `(tiles, signs, grid_coords, eff_rows, eff_cols, expanded_tiles, south_stop_reason)`。
    """
    m_rows = max(max(1, int(rows)), min(30, int(max_rows)))
    m_cols = max(max(1, int(cols)), min(16, int(max_cols)))
    base_rows, base_cols = max(1, int(rows)), max(1, int(cols))

    cur = initial_cur
    cur_r, cur_c = 0, 0
    min_c, max_c = 0, 0
    # 大倍率可采集数百块。只保留不含 HUD 的视口，当前帧和起点仍可做完整画面对比。
    def retain(view: Frame, index: int) -> Frame:
        if keep_strips:
            view, _ = diagnostic_image(view, full_frame=True)
        if observe_tile:
            observe_tile(index, cur_r, view)
        if observer:
            observer.captured(cur_r, cur_c)
        return crop_fn(view).copy() if keep_strips else view

    def strip(index: int) -> Frame:
        return tiles[index] if keep_strips else crop_fn(tiles[index])

    tiles: list[Frame] = [retain(cur, 0)]
    signs: list[tuple[int, int] | None] = []
    grid_coords: list[tuple[int, int]] = [(0, 0)]
    captured: dict[tuple[int, int], int] = {(0, 0): 0}
    # 折返可能落在两列之间。控制拖动的列号保持不变，额外视图只参与拼接。
    returns: dict[int, int] = {}
    expanded = 0
    aborted = False
    south_reason = "ocean_reached"

    def _swipe_coords(dr: int, dc: int, hv: int) -> tuple[int, int, int, int]:
        if dc > 0:
            return (640 + half_h, 290, 640 - half_h, 290)
        if dc < 0:
            return (640 - half_h, 290, 640 + half_h, 290)
        if dr > 0:
            return (640, 290 + hv, 640, 290 - hv)
        return (640, 290 - hv, 640, 290 + hv)

    def _move(
        dr: int, dc: int, *, record: bool = True, hv_override: int | None = None,
        sign_override: tuple[int, int] | None = (0, 0),
    ) -> tuple[bool, bool]:
        nonlocal cur, cur_r, cur_c, min_c, max_c, expanded, aborted
        if runtime.stopped:
            aborted = True
            return (False, True)
        hv = half_v if hv_override is None else max(30, min(180, int(hv_override)))
        dur, delay = (320, settle_ms / 1000) if record else (280, max(220, settle_ms - 60) / 1000)
        gesture = _swipe_coords(dr, dc, hv)
        original = None
        if review is not None:
            nxt = review.drag(cur, gesture, dur, delay)
            if nxt is not None and record and not unchanged_fn(cur, nxt):
                original = nxt
                above = captured.get((cur_r - 1, cur_c + dc)) if dc else None
                nxt = review.select(cur, nxt, (dc * 2 * half_h, dr * 2 * hv), (cur_r + dr, cur_c + dc),
                                    strip(above) if above is not None else None)
        else:
            nxt = None if runtime.swipe(*gesture, duration_ms=dur, post_delay=delay) is False else capture()
        if nxt is None:
            aborted = True
            return (False, True)
        if unchanged_fn(cur, nxt):
            return (False, False)
        cur = nxt
        cur_r += dr
        cur_c += dc
        if record and (cur_r, cur_c) not in captured:
            if review is not None and original is not None and original is not nxt:
                review.remember_original(len(tiles), original)
            captured[(cur_r, cur_c)] = len(tiles)
            tiles.append(retain(nxt, len(tiles)))
            signs.append((dc, dr) if sign_override == (0, 0) else sign_override)
            grid_coords.append((cur_r, cur_c))
            min_c = min(min_c, cur_c)
            max_c = max(max_c, cur_c)
            if not (0 <= cur_r < base_rows and 0 <= cur_c < base_cols):
                expanded += 1
        return (True, False)

    def _walk_to_col(target_c: int, *, record_new: bool = True) -> tuple[bool, bool]:
        while cur_c != target_c:
            sc = 1 if target_c > cur_c else -1
            nxt_key = (cur_r, cur_c + sc)
            rec = bool(record_new) and (nxt_key not in captured)
            moved, is_ab = _move(0, sc, record=rec, sign_override=(sc, 0) if rec else None)
            if is_ab:
                return (False, True)
            if not moved:
                # 尚未到达目标列且外侧仍见陆地时安全重试 1 次，防止单次吞拖导致整行漏拍东/西端。
                side = "right" if sc > 0 else "left"
                if (keep_return is not None and sc > 0 and cur_c < base_cols - 1
                        or border_land_ratio(crop_fn(cur), side, band_px=band_px, model=model) >= land_thresh):
                    moved, is_ab = _move(0, sc, record=rec, sign_override=(sc, 0) if rec else None)
                    if is_ab:
                        return (False, True)
                if not moved:
                    return (False, False)
            if record_new and not rec and keep_return is not None:
                if keep_return(strip(captured[nxt_key]), crop_fn(cur), sc):
                    returns[len(tiles)] = sc
                    grid_coords.append(nxt_key)
                    signs.append((sc, 0))
                    tiles.append(retain(cur, len(tiles)))
        return (True, False)

    def _extend_side(dc: int) -> bool:
        side = "right" if dc > 0 else "left"
        # The first turn establishes the width for later rows. A newly learned
        # hue has no preceding row to confirm it. Check one more view when only
        # the new model sees sea, never repeat a drag at the physical stop.
        verify_edge = model is not None and anchor_nw and cur_r == 0 and dc > 0
        while not runtime.stopped:
            nxt_c = cur_c + dc
            if (nxt_c < min_c or nxt_c > max_c) and (max_c - min_c + 1) >= m_cols:
                break
            current = crop_fn(cur)
            if border_land_ratio(current, side, band_px=band_px, model=model) < land_thresh:
                if not verify_edge or border_land_ratio(current, side, band_px=band_px) < land_thresh:
                    break
                verify_edge = False
                if callable(log := getattr(runtime, "log", None)):
                    log("首行东侧仅动态海色判定为海面，额外核验一次边界。")
            if (keep_return is not None and len(grid_coords) > 1
                    and grid_coords[-1] == (cur_r, cur_c) and grid_coords[-2] == (cur_r-1, cur_c)
                    and _shadow_at_turn(strip(len(tiles)-2), current, side, band_px, 2 * half_v, land_thresh, model)):
                if callable(log := getattr(runtime, "log", None)):
                    log(f"高清扫图第 {cur_r+1} 行{'东' if dc > 0 else '西'}侧暗角经换行重叠核实为海面。")
                break
            rec = (cur_r, nxt_c) not in captured
            moved, is_ab = _move(0, dc, record=rec)
            if is_ab:
                return True
            if not moved:
                break
        return bool(runtime.stopped)

    def _sweep_row(prefer_east: bool, *, skip_init_west: bool = False) -> bool:
        lo_c = min_c
        hi_c = max(max_c, base_cols - 1)
        if cur_c <= lo_c:
            if (not skip_init_west) and _extend_side(-1):
                return True
            reached, is_ab = _walk_to_col(hi_c, record_new=True)
            if is_ab:
                return True
            if reached and _extend_side(1):
                return True
        elif cur_c >= hi_c:
            # 岛屿中段比北端更宽时，先顺手向东扩至见海再回头向西扫回，消除东侧中上段阶梯缺口。
            if _extend_side(1):
                return True
            reached, is_ab = _walk_to_col(lo_c, record_new=True)
            if is_ab:
                return True
            if reached and _extend_side(-1):
                return True
        else:
            # 边角触底回移中间列下移后，先扫更近一端并外扩，再折返扫另一端（跳过已拍列不重复入库）。
            d_west, d_east = cur_c - lo_c, hi_c - cur_c
            first_east = prefer_east if d_west == d_east else (d_east < d_west)
            near_c, far_c = (hi_c, lo_c) if first_east else (lo_c, hi_c)
            near_dc, far_dc = (1, -1) if first_east else (-1, 1)
            ok_n, is_ab = _walk_to_col(near_c, record_new=True)
            if is_ab:
                return True
            if ok_n and _extend_side(near_dc):
                return True
            ok_f, is_ab = _walk_to_col(far_c, record_new=True)
            if is_ab:
                return True
            if ok_f and _extend_side(far_dc):
                return True
        return bool(runtime.stopped)

    # 主循环：基础行 + 无硬次数上限南扩（直至整行见海、物理尽头或 max_rows）。
    while True:
        if _sweep_row(prefer_east=((cur_r % 2) == 0), skip_init_west=(anchor_nw and cur_r == 0)):
            south_reason = "aborted"
            break
        row_items = [
            (c, border_land_ratio(strip(idx), "bottom", band_px=band_px, model=model))
            for idx, (r, c) in enumerate(grid_coords)
            if r == cur_r
        ]
        if keep_strips and callable(log := getattr(runtime, "log", None)):
            log(f"高清扫图第 {cur_r + 1} 行完成，已采集 {len(tiles)} 张。")
        has_south_land = any(rv >= land_thresh for _, rv in row_items)
        in_base = (cur_r + 1) < base_rows
        r_all = [r for r, _ in grid_coords]
        total_rows = max(r_all) - min(r_all) + 1
        if not in_base:
            if not has_south_land:
                south_reason = "ocean_reached"
                break
            if total_rows >= m_rows:
                south_reason = "max_rows_limit"
                break

        moved_s, is_ab = _move(1, 0, record=True)
        if is_ab:
            south_reason = "aborted"
            break
        if not moved_s:
            # 球面边角卡边防早停：若边角先触底但同行中段底边仍有陆地，先横移回中段列重试，必要时加大步长确认。
            big_hv = min(180, half_v + 40)
            cols_in_row = [c for c, _ in row_items]
            mid_c = 0.5 * (min(cols_in_row) + max(cols_in_row)) if cols_in_row else float(cur_c)
            retry_cands = [c for c, rv in row_items if c != cur_c and rv >= corner_retry_thresh]
            if retry_cands:
                retry_c = min(retry_cands, key=lambda c: (abs(c - mid_c), abs(c - cur_c)))
                orig_c = cur_c
                _, is_ab = _walk_to_col(retry_c, record_new=False)
                if is_ab:
                    south_reason = "aborted"
                    break
                if cur_c != orig_c:
                    moved_s, is_ab = _move(1, 0, record=True, sign_override=None)
                    if is_ab:
                        south_reason = "aborted"
                        break
                    if (not moved_s) and big_hv > half_v:
                        moved_s, is_ab = _move(1, 0, record=True, hv_override=big_hv, sign_override=None)
                        if is_ab:
                            south_reason = "aborted"
                            break
            elif any(c == cur_c and rv >= corner_retry_thresh for c, rv in row_items) and big_hv > half_v:
                moved_s, is_ab = _move(1, 0, record=True, hv_override=big_hv)
                if is_ab:
                    south_reason = "aborted"
                    break
            if not moved_s:
                south_reason = "physical_edge" if has_south_land else "ocean_reached"
                break

    # 北侧兜底回滑（最多追加 1 行；同时检查相邻帧与 tiles[0] 防止触顶空滑）。
    r_all = [r for r, _ in grid_coords]
    top_r = min(r_all)
    top_trunc = any(
        border_land_ratio(strip(idx), "top", band_px=band_px, model=model) >= land_thresh
        for (r, _), idx in captured.items()
        if r == top_r
    )
    if (not aborted) and (not runtime.stopped) and top_trunc and (max(r_all) - top_r + 1) < m_rows:
        while cur_r > top_r and not runtime.stopped:
            prev_cur = cur
            if runtime.swipe(640, 290 - half_v, 640, 290 + half_v, duration_ms=280, post_delay=0.22) is False:
                return tiles, signs, grid_coords, 0, 0, expanded, "aborted"
            nxt = capture()
            if nxt is None:
                return tiles, signs, grid_coords, 0, 0, expanded, "aborted"
            cur = nxt
            cur_r -= 1
            if unchanged_fn(prev_cur, nxt) or unchanged_fn(initial_cur, nxt):
                break
        if _move(-1, 0, record=True, sign_override=None)[0]:
            _sweep_row(prefer_east=(cur_c <= min_c))
        if aborted:
            south_reason = "aborted"

    r_fin, c_fin = [r for r, _ in grid_coords], [c for _, c in grid_coords]
    if returns:
        # 偶数为原列，奇数为相邻列之间的补帧。相同的原列在所有行仍有相同编号。
        grid_coords = [(r, 2*c + returns.get(i, 0)) for i, (r, c) in enumerate(grid_coords)]
        if callable(log := getattr(runtime, "log", None)):
            log(f"按实际位移保留 {len(returns)} 张折返图块。")
    return (
        tiles, signs, grid_coords,
        max(r_fin) - min(r_fin) + 1, max(c_fin) - min(c_fin) + 1,
        expanded, south_reason,
    )


def expand_2d_grid_edges(
    runtime: Any,
    cur: Frame,
    tiles: list[Frame],
    signs: list[tuple[int, int] | None],
    grid_coords: list[tuple[int, int]],
    *,
    cur_r: int,
    cur_c: int,
    half_h: int,
    half_v: int,
    max_rows: int = 12,
    max_cols: int = 8,
    crop_fn: Callable[[Frame], Frame],
    still_open: Callable[[Frame], bool],
    unchanged_fn: Callable[[Frame, Frame], bool],
    land_thresh: float = 0.12,
    band_px: int = 28,
) -> tuple[int, int, int]:
    """向后兼容后置外扩入口：对已有基础网格继续南扩至见海/物理尽头或 `max_rows`（上限 12×8）。"""
    added = 0
    m_rows, m_cols = max(1, min(12, int(max_rows))), max(1, min(8, int(max_cols)))
    captured: dict[tuple[int, int], int] = {rc: i for i, rc in enumerate(grid_coords)}

    def _step(dr: int, dc: int, *, hv: int | None = None, sign_ov: tuple[int, int] | None = (0, 0), rec: bool = True) -> bool:
        nonlocal cur, cur_r, cur_c, added
        if runtime.stopped:
            return False
        sv = half_v if hv is None else max(30, min(180, int(hv)))
        coords = (
            (640 + half_h, 290, 640 - half_h, 290) if dc > 0 else
            (640 - half_h, 290, 640 + half_h, 290) if dc < 0 else
            (640, 290 + sv, 640, 290 - sv) if dr > 0 else
            (640, 290 - sv, 640, 290 + sv)
        )
        runtime.swipe(*coords, duration_ms=320 if rec else 280, post_delay=0.28 if rec else 0.22)
        nxt = runtime.capture()
        if nxt is None or not still_open(nxt) or unchanged_fn(cur, nxt):
            return False
        cur = nxt
        cur_r += dr
        cur_c += dc
        if rec and (cur_r, cur_c) not in captured:
            captured[(cur_r, cur_c)] = len(tiles)
            tiles.append(nxt)
            signs.append((dc, dr) if sign_ov == (0, 0) else sign_ov)
            grid_coords.append((cur_r, cur_c))
            added += 1
        return True

    while not runtime.stopped:
        r_vals = [r for r, _ in grid_coords]
        c_vals = [c for _, c in grid_coords]
        mr = max(r_vals)
        row_bt = [(c, border_land_ratio(crop_fn(tiles[i]), "bottom", band_px=band_px)) for (r, c), i in captured.items() if r == mr]
        if (mr - min(r_vals) + 1) >= m_rows or not any(rv >= land_thresh for _, rv in row_bt):
            break
        ok_s = _step(1, 0)
        if not ok_s:
            mid_c = 0.5 * (min(c_vals) + max(c_vals))
            rcands = [c for c, rv in row_bt if c != cur_c and rv >= max(land_thresh, 0.14)]
            if rcands:
                tc = min(rcands, key=lambda c: abs(c - mid_c))
                while cur_c != tc and _step(0, 1 if tc > cur_c else -1, rec=False):
                    pass
                ok_s = _step(1, 0, sign_ov=None) or (min(180, half_v + 40) > half_v and _step(1, 0, hv=min(180, half_v + 40), sign_ov=None))
            if not ok_s:
                break
        go_east = cur_c <= min(c_vals)
        step_dc = 1 if go_east else -1
        for _ in range(max(0, max(c_vals) - min(c_vals))):
            if not _step(0, step_dc):
                break
        side = "right" if go_east else "left"
        while (max(c for _, c in grid_coords) - min(c for _, c in grid_coords) + 1) < m_cols:
            if border_land_ratio(crop_fn(cur), side, band_px=band_px) < land_thresh or not _step(0, step_dc):
                break

    r_all, c_all = [r for r, _ in grid_coords], [c for _, c in grid_coords]
    return (max(r_all) - min(r_all) + 1, max(c_all) - min(c_all) + 1, added)


__all__ = [
    "border_land_ratio",
    "compute_outer_border_land_ratios",
    "expand_2d_grid_edges",
    "format_coverage_summary",
    "sweep_2d_grid_adaptive",
]
