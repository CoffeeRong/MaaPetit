"""可插拔 `M` 地图物体识别（普通树 / 果树 / 建筑）、增量合并与诊断图导出。

一期提供零模型 `ClassicalVoxelObjectDetector`：
- 大核局部地面 LAB 背景估计（抗四季草色/雪地/右侧暗角），计算前景相对色差。
- 结合单树等效尺度、方正度、实心度、相对饱和度异常、屋脊亮带与正下方居中细暗树干
  核心分离单棵树、粘连树簇与同色绿顶屋/圆顶屋。
- 果树分类采用树冠外轮廓填洞后内缩 ROI 的掩膜归一化 `DoG(a*)` (`σ=0.6` vs `2.4`)
  + `0.08 * lapL_p95`（规避 3D 立方体受光面渐变导致的全局 `ΔE` 重叠），辅以蓝/紫/黄果判据。
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field, replace
import math
from typing import Any, Literal, Protocol, runtime_checkable

import cv2
import numpy as np

from maapetit.agent.img_types import Frame, MaskBool, U8Array
from ._scan_crowns import detect_scan_crowns, scan_crowns
from ._map_diagnostic import render_diagnostic_overlay
from .flat_map import mask_chunk_lines
from .weighted_grid import capture_building_mask, decode_building_mask, encode_building_mask

TreeSpecies = Literal["plain", "fruit"]


@dataclass
class TreeObject:
    """透视拉正全景坐标系下的单棵树记录。"""

    id: str
    x: float
    y: float
    approach_x: float
    approach_y: float
    species: TreeSpecies
    has_fruit_now: bool
    confidence: float
    dot_score: float
    bbox: tuple[int, int, int, int]  # (x, y, w, h)
    detector: str = "classical_voxel_v1"
    removed: bool = False
    # x/y 始终是界面上可见的树冠，trunk 是同一底图坐标系下的碰撞中心。
    trunk: tuple[float, float] | None = None

    @property
    def trunk_xy(self) -> tuple[float, float]:
        return self.trunk or (self.x, self.y)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id), "x": round(float(self.x), 2), "y": round(float(self.y), 2),
            "approach_x": round(float(self.approach_x), 2), "approach_y": round(float(self.approach_y), 2),
            "species": self.species, "has_fruit_now": bool(self.has_fruit_now),
            "confidence": round(float(self.confidence), 3), "dot_score": round(float(self.dot_score), 3),
            "bbox": [int(v) for v in self.bbox], "detector": str(self.detector), "removed": bool(self.removed),
            **({"trunk": [round(v, 2) for v in self.trunk]} if self.trunk else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TreeObject:
        bb = data.get("bbox", [0, 0, 0, 0])
        sp: TreeSpecies = "fruit" if str(data.get("species", "plain")) == "fruit" else "plain"
        raw = data.get("trunk")
        trunk = None
        if (isinstance(raw, (tuple, list)) and len(raw) == 2
                and all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in raw)):
            point = (float(raw[0]), float(raw[1]))
            if math.dist(point, (float(data["x"]), float(data["y"]))) <= 5 * max(1, int(bb[2]), int(bb[3])):
                trunk = point
        return cls(
            id=str(data["id"]), x=float(data["x"]), y=float(data["y"]),
            approach_x=float(data.get("approach_x", data["x"])),
            approach_y=float(data.get("approach_y", data["y"])),
            species=sp, has_fruit_now=bool(data.get("has_fruit_now", sp == "fruit")),
            confidence=float(data.get("confidence", 0.0)), dot_score=float(data.get("dot_score", 0.0)),
            bbox=(int(bb[0]), int(bb[1]), int(bb[2]), int(bb[3])),
            detector=str(data.get("detector", "classical_voxel_v1")), removed=bool(data.get("removed", False)), trunk=trunk,
        )


@dataclass
class BuildingObject:
    """建筑障碍记录；`mask` 为 bbox 内降采样二值掩膜（<=64x64），缺失时回退 bbox 栅格化。"""

    id: str
    x: float
    y: float
    bbox: tuple[int, int, int, int]
    area: float
    kind: str = "building"
    confidence: float = 0.85
    mask: U8Array | None = field(default=None, repr=False, compare=False)
    polygon: tuple[tuple[float, float], ...] | None = None

    def covers(self, x: float, y: float) -> bool:
        """Sample the saved footprint in its own box, including after map rescaling."""
        left, top, width, height = self.bbox
        if not (left <= x < left+width and top <= y < top+height):
            return False
        mask = self.mask
        if mask is None or mask.ndim != 2 or not mask.size:
            return True
        rows, cols = mask.shape
        return bool(mask[min(rows-1, int((y-top)*rows/height)), min(cols-1, int((x-left)*cols/width))])

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": str(self.id), "x": round(float(self.x), 2), "y": round(float(self.y), 2),
            "bbox": [int(v) for v in self.bbox], "area": round(float(self.area), 1),
            "kind": str(self.kind), "confidence": round(float(self.confidence), 3),
        }
        if self.mask is not None:
            out["mask"] = encode_building_mask(self.mask)
        if self.polygon:
            out["polygon"] = [[int(round(float(v))) for v in p] for p in self.polygon]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BuildingObject:
        bb = data.get("bbox", [0, 0, 0, 0])
        poly = data.get("polygon")
        return cls(
            id=str(data["id"]), x=float(data["x"]), y=float(data["y"]),
            bbox=(int(bb[0]), int(bb[1]), int(bb[2]), int(bb[3])),
            area=float(data.get("area", 0.0)), kind=str(data.get("kind", "building")),
            confidence=float(data.get("confidence", 0.85)),
            mask=decode_building_mask(data.get("mask")),
            polygon=tuple((float(p[0]), float(p[1])) for p in poly) if isinstance(poly, (list, tuple)) and poly else None,
        )


@dataclass
class MapObjectResult:
    """单次全岛物体识别汇总结果。"""

    trees: list[TreeObject] = field(default_factory=list)
    buildings: list[BuildingObject] = field(default_factory=list)
    detector: str = "classical_voxel_v1"
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "detector": str(self.detector),
            "trees": [t.to_dict() for t in self.trees],
            "buildings": [b.to_dict() for b in self.buildings],
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MapObjectResult:
        return cls(
            trees=[TreeObject.from_dict(x) for x in data.get("trees", ()) if isinstance(x, dict)],
            buildings=[BuildingObject.from_dict(x) for x in data.get("buildings", ()) if isinstance(x, dict)],
            detector=str(data.get("detector", "classical_voxel_v1")),
            meta=dict(data.get("meta", {})) if isinstance(data.get("meta"), dict) else {},
        )


@runtime_checkable
class MapObjectDetector(Protocol):
    """可插拔地图物体检测协议（二期可无缝切换 `OnnxVoxelObjectDetector`）。"""

    name: str

    def detect(self, pano_rect_bgr: Frame, *, meta: dict[str, Any] | None = None) -> MapObjectResult: ...


def _estimate_local_bg_lab(lab_u8: Frame, canopy_px: float) -> Frame:
    """降采样 1/4 后做大核中值滤波估算局部地面 LAB 背景，抗四季地色与右侧暗角。"""
    h, w = lab_u8.shape[:2]
    ds = 4 if min(h, w) >= 160 else (2 if min(h, w) >= 80 else 1)
    sw, sh = max(8, w // ds), max(8, h // ds)
    small = cv2.resize(lab_u8, (sw, sh), interpolation=cv2.INTER_AREA) if ds > 1 else lab_u8
    k = max(5, int(round((canopy_px * 3.4) / ds)) | 1)
    k = min(k, max(5, (min(sw, sh) // 2) * 2 - 1))
    bg_small = cv2.medianBlur(small, k)
    if ds > 1:
        return cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
    return bg_small


def visible_pixels(image: Frame) -> MaskBool:
    """BGR pixels observed by the scan. Keep one byte per pixel."""
    mask = cv2.inRange(image, np.zeros(3, np.uint8), np.full(3, 6, np.uint8))
    cv2.bitwise_not(mask, dst=mask)
    return mask.view(np.bool_)


def _contour_solidity(mask_u8: Frame) -> float:
    cnts, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return 0.0
    cnt = max(cnts, key=cv2.contourArea)
    hull_a = float(cv2.contourArea(cv2.convexHull(cnt)))
    return (float(cv2.contourArea(cnt)) / hull_a) if hull_a > 1.0 else 0.0


def _fill_external_holes(mask_u8: Frame) -> Frame:
    """填充树冠外轮廓内部空洞，防止蓝/紫/白/鲜红果实色相跳出叶色范围被扣洞丢失。"""
    cnts, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return mask_u8
    filled = np.zeros_like(mask_u8)
    cv2.drawContours(filled, cnts, -1, (1,), thickness=cv2.FILLED)
    return filled


_WB_GAIN_LO, _WB_GAIN_HI = 0.80, 1.35


def _unwarp_y_stretch(meta: dict[str, Any] | None) -> float:
    """读取球面展平纵向拉伸系数（宽高比/冠幅估计需按 1/y_stretch 补偿）。"""
    md = meta or {}
    return max(0.5, min(2.5, float((md.get("unwarp") or {}).get("y_stretch", md.get("y_stretch", 1.0)) or 1.0)))


def _normalize_map_white_balance(
    bgr: Frame, valid_mask: MaskBool | None = None,
) -> tuple[Frame, dict[str, Any]]:
    """有效区高亮低梯度像素各通道中位数白平衡；暖/冷色温偏色会击穿 HSV/LAB 硬门限（审查 §6 P0）。"""
    h, w = bgr.shape[:2]
    vb = valid_mask if (valid_mask is not None and getattr(valid_mask, "shape", None) == (h, w)) else np.ones((h, w), bool)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv_s = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[:, :, 1]
    # 白平衡必须有“中性亮点”作参考：先要求存在低饱和高亮像素（暖偏雪 S 可到 60~65）。
    # 无雪春夏岛若只有高饱和黄沙滩（S≈120~155），没有中性参考，宁可不做白平衡，避免把沙滩当白点。
    neutral = vb & (gray >= 180) & (hsv_s <= 88)
    if int(np.count_nonzero(neutral)) < 500:
        return bgr, {"gains": [1.0, 1.0, 1.0], "applied": False, "samples": int(np.count_nonzero(neutral))}
    cand = vb & (gray >= 180)
    # Only scenes with enough neutral samples need a full gradient.
    grad = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    hi = cand & (grad <= float(np.percentile(grad[cand], 35.0)))
    med = [float(np.median(bgr[:, :, c][hi])) for c in range(3)]
    tgt = sum(med) / 3.0
    gains = [min(_WB_GAIN_HI, max(_WB_GAIN_LO, tgt / max(1.0, m))) for m in med]
    applied = max(abs(g - 1.0) for g in gains) >= 0.03
    if applied:
        # Three independent 8-bit channels need just 768 corrected values.
        ramp = np.arange(256, dtype=np.float32)[:, None, None]
        lut = np.minimum(255., ramp * np.asarray(gains, np.float32)).astype(np.uint8)
        bgr = cv2.LUT(bgr, lut)
    return bgr, {"gains": [round(g, 4) for g in gains], "applied": bool(applied), "samples": int(np.count_nonzero(hi))}


def _passes_building_gate(area: float, bw: int, bh: int, a_ref: float, canopy_px: float) -> bool:
    """单栋硬门控：面积/长边/填充率，噪声与巨形异形连通域不再无上限兜底为 BUILDING。"""
    return (
        float(area) <= 28.0 * a_ref
        and max(int(bw), int(bh)) <= 9.5 * canopy_px
        and float(area) / float(max(1, int(bw) * int(bh))) >= 0.42
    )


def _detect_trunk_below(
    lab_u8: Frame, bg_lab: Frame, comp_mask: MaskBool, bbox: tuple[int, int, int, int],
) -> tuple[bool, bool, float]:
    """检测树冠正下方是否存在居中细暗树干核心，返回 `(has_trunk, is_wide_wall, trunk_dl)`。"""
    h_img, w_img = lab_u8.shape[:2]
    x, y, bw, bh = bbox
    y0 = min(h_img, y + max(1, bh - 2))
    y1 = min(h_img, y + bh + max(4, int(round(bh * 0.65))))
    if y1 - y0 < 2 or bw < 4:
        return (False, False, 0.0)
    x0, x1 = max(0, x), min(w_img, x + bw)

    sub_l = lab_u8[y0:y1, x0:x1, 0].astype(np.float32)
    sub_bg = bg_lab[y0:y1, x0:x1, 0].astype(np.float32, copy=False)
    # The mask is local to the tight component. Only its bottom rows can
    # overlap the search window below it.
    not_canopy = np.ones(sub_l.shape, dtype=bool)
    overlap = y + bh - y0
    if overlap > 0:
        not_canopy[:overlap] = ~comp_mask[-overlap:]

    side_vals: list[Frame] = []
    pad = max(3, int(round(bw * 0.28)))
    if x0 - pad >= 0:
        side_vals.append(lab_u8[y0:y1, x0 - pad : x0, 0].reshape(-1))
    if x1 + pad <= w_img:
        side_vals.append(lab_u8[y0:y1, x1 : x1 + pad, 0].reshape(-1))
    ref_l = float(np.median(sub_bg))
    if side_vals:
        side_cat = np.concatenate(side_vals).astype(np.float32)
        if side_cat.size >= 6:
            # 仅在局部背景被密树拉低时温和补正，避免雪地/沙滩交界把树干投影拉宽。
            ref_l = min(ref_l + 18.0, max(ref_l, float(np.percentile(side_cat, 65))))

    dl_map = np.maximum(sub_bg - sub_l, np.minimum(ref_l, sub_bg + 18.0) - sub_l)
    valid_dl = dl_map[not_canopy]
    if valid_dl.size < 4:
        return (False, False, 0.0)
    peak_dl = float(np.percentile(valid_dl, 95))
    # 用 peak_dl 的 52% 提取树干核心，剥离外围淡灰地面投影以免误扩成等宽墙体。
    dl_thresh = max(max(20.0, min(34.0, ref_l * 0.24)), peak_dl * 0.52)
    dark = (not_canopy & (dl_map >= dl_thresh)).astype(np.uint8)
    n_cc, lbl, st, ct = cv2.connectedComponentsWithStats(dark, connectivity=8)
    if n_cc <= 1:
        return (False, False, 0.0)

    best_score = -1.0
    best: tuple[int, int, int, float, float] | None = None
    mid_x = (x1 - x0) * 0.5
    for idx in range(1, n_cc):
        _, ty, tw, th, ta = (int(st[idx, c]) for c in range(5))
        if ta < 4 or ty > max(3, int(round(bh * 0.25))):
            continue
        offset_ratio = abs(float(ct[idx][0]) - mid_x) / float(max(1, bw))
        if offset_ratio > 0.34:
            continue
        score = float(ta) * (1.0 - offset_ratio)
        if score > best_score:
            best_score = score
            best = (tw, th, ta, offset_ratio, float(np.percentile(dl_map[lbl == idx], 75)))

    if best is None:
        return (False, False, 0.0)
    tw, th, ta, offset_ratio, dl_val = best
    w_ratio = tw / float(max(1, bw))
    h_ratio = th / float(max(1, bh))
    fill_ratio = ta / float(max(1, tw * th))
    is_wide_wall = w_ratio >= 0.96 and h_ratio >= 0.58 and fill_ratio >= 0.72
    # 搜索窗 y1 - y0 = round(0.65*bh) + 2，球面展平后 bh≈17..22 时真树干可达 0.78*bh；宽实心墙仍由 is_wide_wall 拦截。
    has_trunk = (
        (not is_wide_wall)
        and (0.16 <= w_ratio <= 1.0)
        and (0.09 <= h_ratio <= 0.86)
        and (offset_ratio <= 0.28)
        and (dl_val >= 22.0)
    )
    return (has_trunk, is_wide_wall, dl_val)


def _has_bright_roof_ridge(lab_u8: Frame, comp_mask: MaskBool, bbox: tuple[int, int, int, int]) -> bool:
    """检测绿顶坡屋顶中部的亮色横屋脊带（`L_row - L_med >= 26` 且覆盖整宽）。"""
    x, y, bw, bh = bbox
    if min(bw, bh) < 16 or max(bw, bh) / float(min(bw, bh)) < 1.28:
        return False
    sub_l = lab_u8[y : y + bh, x : x + bw, 0].astype(np.float32)
    sub_m = comp_mask
    vals = sub_l[sub_m]
    if vals.size < 40:
        return False
    med_l = float(np.median(vals))
    for r in range(max(1, bh // 6), min(bh - 1, bh - bh // 6)):
        rm = sub_m[r, :]
        if int(np.count_nonzero(rm)) >= max(8, int(bw * 0.7)) and float(np.mean(sub_l[r, rm])) - med_l >= 26.0:
            return True
    return False


def _score_fruit_spots(
    lab: Frame, mask: MaskBool, canopy_px: float,
    *, combo_thresh: float = 2.60, da_thresh: float = 1.32,
) -> tuple[TreeSpecies, float, float]:
    """用填洞后树冠内缩 ROI 的掩膜归一化 `DoG(a*) + 0.08 * lapL_p95` 判定果树/普通树。"""
    crop_m = _fill_external_holes(mask.astype(np.uint8))

    scale_f = max(0.5, min(2.0, canopy_px / 24.0))
    m_int = cv2.erode(crop_m, np.ones((3, 3), dtype=np.uint8)) > 0
    k_roi = max(5, int(round(7 * scale_f)) | 1)
    roi = cv2.erode(crop_m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_roi, k_roi))) > 0
    if int(np.count_nonzero(roi)) < 16:
        roi = m_int
    if int(np.count_nonzero(roi)) < 9:
        return ("plain", 0.0, 0.0)

    crop_lab = lab.astype(np.float32)
    crop_lab[:, :, 0] *= 100.0 / 255.0
    crop_lab[:, :, 1:] -= 128.0
    mf = m_int.astype(np.float32)
    sig_s, sig_l = max(0.5, 0.6 * scale_f), max(1.8, 2.4 * scale_f)
    den_s = cv2.GaussianBlur(mf, (0, 0), sig_s) + 1e-6
    den_l = cv2.GaussianBlur(mf, (0, 0), sig_l) + 1e-6

    a_ch, b_ch = crop_lab[:, :, 1], crop_lab[:, :, 2]
    s_a = cv2.GaussianBlur(a_ch * mf, (0, 0), sig_s) / den_s
    l_a = cv2.GaussianBlur(a_ch * mf, (0, 0), sig_l) / den_l
    da_p95 = float(np.percentile(np.maximum(0.0, s_a - l_a)[roi], 95))

    m_lap = (cv2.erode(mf, np.ones((3, 3), dtype=np.uint8)) > 0.5) & roi
    if int(np.count_nonzero(m_lap)) < 6:
        m_lap = roi
    lap_l = np.abs(cv2.Laplacian(crop_lab[:, :, 0], cv2.CV_32F, ksize=3))
    combo = da_p95 + 0.08 * float(np.percentile(lap_l[m_lap], 95))
    if combo >= combo_thresh and da_p95 >= da_thresh:
        return ("fruit", combo, da_p95)

    # 辅助判据：兼容蓝/紫/纯黄等非红橙色果实（要求 >= 2 个高对比紧凑色度斑点，避开受光渐变）。
    s_b = cv2.GaussianBlur(b_ch * mf, (0, 0), sig_s) / den_s
    l_b = cv2.GaussianBlur(b_ch * mf, (0, 0), sig_l) / den_l
    dc = np.hypot(s_a - l_a, s_b - l_b)
    n_sp, _, st_sp, _ = cv2.connectedComponentsWithStats((roi & (dc >= 5.0)).astype(np.uint8), connectivity=8)
    max_spot_a = max(12, int(round(0.14 * max(1, int(np.count_nonzero(roi))))))
    valid_spots = sum(1 for k in range(1, n_sp) if 2 <= int(st_sp[k, cv2.CC_STAT_AREA]) <= max_spot_a)
    dc_roi = dc[roi]
    dc_p95 = float(np.percentile(dc_roi, 95))
    if valid_spots >= 2 and float(dc_roi.max()) >= 8.0 and dc_p95 >= 3.8:
        return ("fruit", max(combo, dc_p95), da_p95)
    return ("plain", combo, da_p95)


def _separate_lobes(mask: MaskBool, pitch: float) -> list[MaskBool]:
    """Only cut where the silhouette narrows between two observed lobes."""
    vertical = mask.shape[0] >= mask.shape[1]
    stripe = mask if vertical else mask.T
    width = stripe.sum(axis=1)
    step = max(1, round(.48*pitch))
    shoulder = np.minimum(width[:-2*step], width[2*step:])
    valleys = width[step:-step] < .75*shoulder
    cuts = [0]
    for start, stop in np.flatnonzero(np.diff(np.pad(valleys, 1))).reshape(-1, 2):
        segment = width[start+step:stop+step]
        neck = np.flatnonzero(segment == segment.min())
        # In a vertical pair the exposed narrow stem belongs to the
        # upper face. In a lateral pair split at the narrowest point.
        cuts.append(int(stop+step if vertical else start+step+(neck[0]+neck[-1]+1)//2))
    cuts.append(len(stripe))
    if not 3 <= len(cuts) <= 7 or any(not .6*pitch <= span <= 1.7*pitch for span in np.diff(cuts)):
        return []
    parts: list[MaskBool] = []
    for start, stop in zip(cuts, cuts[1:]):
        part = np.zeros_like(stripe)
        part[start:stop] = stripe[start:stop]
        parts.append(part if vertical else part.T)
    return parts


def _try_split_cluster(sub_mask: MaskBool, canopy_px: float) -> list[MaskBool]:
    """用距离变换局部极大值 + 分水岭尝试切分粘连的双排/簇状树冠。"""
    if min(sub_mask.shape) <= 1.38*canopy_px and max(sub_mask.shape) >= 1.75*canopy_px:
        return _separate_lobes(sub_mask, canopy_px)
    dist = cv2.distanceTransform(sub_mask.astype(np.uint8), cv2.DIST_L2, 5)
    max_d = float(dist.max())
    if max_d < max(4.0, canopy_px * 0.25):
        return []
    k_peak = max(5, int(round(canopy_px * 0.65)) | 1)
    peaks = (dist == cv2.dilate(dist, np.ones((k_peak, k_peak), dtype=np.uint8))) & (dist >= max(4.5, max_d * 0.52))
    n_pk, _, _, pk_ct = cv2.connectedComponentsWithStats(peaks.astype(np.uint8), connectivity=8)
    seeds: list[tuple[int, int]] = []
    min_sep = canopy_px * 0.70
    for k in range(1, n_pk):
        sx, sy = int(round(pk_ct[k][0])), int(round(pk_ct[k][1]))
        if all(math.hypot(sx - ox, sy - oy) >= min_sep for ox, oy in seeds):
            seeds.append((sx, sy))
    if len(seeds) < 2:
        # A flat ridge supplies no centers. The optical row detector can
        # still recover adjacent trees with measured rims and stems.
        return []

    markers = np.zeros(sub_mask.shape, dtype=np.int32)
    markers[~sub_mask] = 1
    for i, (sx, sy) in enumerate(seeds, start=2):
        markers[sy, sx] = i
    inv = np.clip((max_d - dist) / max(max_d, 1e-4) * 255.0, 0, 255).astype(np.uint8)
    cv2.watershed(cv2.cvtColor(inv, cv2.COLOR_GRAY2BGR), markers)
    parts = [sub_mask & (markers == i) for i in range(2, 2 + len(seeds))]
    parts = [pm for pm in parts if int(np.count_nonzero(pm)) >= 16]
    return parts if len(parts) >= 2 else []


class ClassicalVoxelObjectDetector:
    """零模型跨季节体素树/果树/建筑分离器（实现 `MapObjectDetector` Protocol）。"""

    name: str = "classical_voxel_v1"

    def __init__(
        self, *, default_canopy_px: float = 23.0, fruit_combo_thresh: float = 2.60,
        fruit_da_thresh: float = 1.32, enable_seasonal_foliage: bool = True,
    ) -> None:
        self.default_canopy_px = float(default_canopy_px)
        self.fruit_combo_thresh = float(fruit_combo_thresh)
        self.fruit_da_thresh = float(fruit_da_thresh)
        self.enable_seasonal_foliage = bool(enable_seasonal_foliage)

    def _estimate_canopy_scale(self, canopy_mask: Frame, meta: dict[str, Any] | None) -> float:
        md = meta or {}
        ys = _unwarp_y_stretch(meta)
        # v2 底图 (ys>=1.15) 已把 3D 俯斜压扁的树冠拉回 1:1 方正；只有 v1 压扁图 (ys<1.15) 才需要再补纵向压缩。
        eff_ar_ys = 1.0 if ys >= 1.15 else ys
        # 下界 20.5 px（scale=1）：细碎台阶/暖影会把参考冠幅拉低，进而把真树全部挤进超大连通域（审查 §6 P0）。
        floor_px = max(10.0, 20.5 * max(0.5, min(2.0, float(md.get("scale", 1.0) or 1.0))))
        if md.get("canopy_px") is not None:
            return max(floor_px, float(md["canopy_px"]))
        if md.get("tile_px") is not None:
            return max(floor_px, float(md["tile_px"]) * 2.45)
        base = max(floor_px, self.default_canopy_px * float(md.get("scale", 1.0) or 1.0))
        n_cc, lbl, st, _ = cv2.connectedComponentsWithStats(canopy_mask, connectivity=8)
        lo_a, hi_a = (base * 0.55) ** 2, (base * 1.45) ** 2
        sizes: list[float] = []
        for i in range(1, n_cc):
            x, y, bw, bh, area = (int(st[i, c]) for c in range(5))
            if not (lo_a <= area <= hi_a) or min(bw, bh) < 8 or not (0.80 <= bw / (float(bh) / eff_ar_ys) <= 1.25):
                continue
            if _contour_solidity((lbl[y : y + bh, x : x + bw] == i).astype(np.uint8)) >= 0.88:
                sizes.append(math.sqrt(float(area) / eff_ar_ys))
        if len(sizes) >= 4:
            return float(max(floor_px, max(base * 0.72, min(base * 1.32, float(np.median(sizes))))))
        return base

    def detect(self, pano_rect_bgr: Frame, *, meta: dict[str, Any] | None = None) -> MapObjectResult:
        if pano_rect_bgr is None or getattr(pano_rect_bgr, "ndim", 0) != 3 or pano_rect_bgr.size == 0:
            return MapObjectResult(detector=self.name, meta={"reason": "empty_image"})
        h_img, w_img = pano_rect_bgr.shape[:2]
        md = meta or {}
        vm = md.get("valid_mask")
        valid_bool = (
            np.asarray(vm) > 0 if (vm is not None and getattr(vm, "shape", None) == (h_img, w_img))
            else np.ones((h_img, w_img), dtype=bool)
        )
        raw_tile_px = float(md.get("tile_px") or 0.0)
        # 平面区块拉正图（含「区域负荷显示」荧光绿 16×16 网格线）：在区块交界邻域剔除纯荧光绿网格线，
        # 避免绿线被误检为树冠或长条形 green_roof 建筑（曾导致全岛被 16×16 假建筑墙切碎）。
        flat = bool(md.get("flat_rectified")) or isinstance(md.get("chunk_grid"), dict)
        # The foliage colour gate removes even true green pixels around
        # a grid line. It must not invalidate a whole row of visible faces.

        # 高清区块拉正图（32 px/cell，6656×6144）下形态学核与树冠尺度基准是按 ~10 px/cell 标定的；
        # 统一先降采样至 10 px/cell 检测再无损映射回原图分辨率（既消除小雪影假建筑，也将耗时从 8.5s 降至 0.6s）。
        if raw_tile_px > 14.0 and md.get("canopy_px") is None and min(h_img, w_img) >= 256:
            ds_ratio = 10.0 / raw_tile_px
            sw = max(64, int(round(w_img * ds_ratio)))
            sh = max(64, int(round(h_img * ds_ratio)))
            small_bgr = cv2.resize(pano_rect_bgr, (sw, sh), interpolation=cv2.INTER_AREA)
            observed = None
            if flat:
                observed = cv2.resize(valid_bool.view(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST).view(np.bool_)
                mask_chunk_lines(pano_rect_bgr, valid_bool, round(raw_tile_px))
            small_vm = cv2.resize(valid_bool.view(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST)
            sub_res = self._classify(small_bgr, small_vm.view(np.bool_), dict(md, tile_px=10., scale=1.), observed)
            inv_x = float(w_img) / float(sw)
            inv_y = float(h_img) / float(sh)
            inv_a = inv_x * inv_y
            scaled_trees = [
                replace(
                    t,
                    x=round(t.x * inv_x, 2),
                    y=round(t.y * inv_y, 2),
                    approach_x=round(min(float(w_img - 1), t.approach_x * inv_x), 2),
                    approach_y=round(min(float(h_img - 1), t.approach_y * inv_y), 2),
                    bbox=(
                        int(round(t.bbox[0] * inv_x)),
                        int(round(t.bbox[1] * inv_y)),
                        max(1, int(round(t.bbox[2] * inv_x))),
                        max(1, int(round(t.bbox[3] * inv_y))),
                    ),
                )
                for t in sub_res.trees
            ]
            scaled_bldgs = [
                replace(
                    bd,
                    x=round(bd.x * inv_x, 2),
                    y=round(bd.y * inv_y, 2),
                    area=round(bd.area * inv_a, 1),
                    bbox=(
                        int(round(bd.bbox[0] * inv_x)),
                        int(round(bd.bbox[1] * inv_y)),
                        max(1, int(round(bd.bbox[2] * inv_x))),
                        max(1, int(round(bd.bbox[3] * inv_y))),
                    ),
                    polygon=(
                        tuple((round(px * inv_x, 1), round(py * inv_y, 1)) for px, py in bd.polygon)
                        if bd.polygon else None
                    ),
                )
                for bd in sub_res.buildings
            ]
            out_meta = dict(sub_res.meta)
            out_meta["canopy_px"] = round(float(out_meta.get("canopy_px", 24.5)) * 0.5 * (inv_x + inv_y), 2)
            out_meta["a_ref"] = round(float(out_meta.get("a_ref", 600.0)) * inv_a, 1)
            out_meta["downsampled_from_tile_px"] = round(raw_tile_px, 2)
            return MapObjectResult(trees=scaled_trees, buildings=scaled_bldgs, detector=self.name, meta=out_meta)

        observed = valid_bool.copy() if flat else None
        if flat:
            mask_chunk_lines(pano_rect_bgr, valid_bool, round(raw_tile_px) if raw_tile_px >= 6.0 else 32)
        return self._classify(pano_rect_bgr, valid_bool, md, observed)

    def _classify(
        self, pano_rect_bgr: Frame, valid_bool: MaskBool, md: dict[str, Any], observed: MaskBool | None,
    ) -> MapObjectResult:
        flat = observed is not None
        h_img, w_img = pano_rect_bgr.shape[:2]
        wb_img, wb_meta = _normalize_map_white_balance(pano_rect_bgr, valid_bool)
        ys_comp = _unwarp_y_stretch(md)

        hsv = cv2.cvtColor(wb_img, cv2.COLOR_BGR2HSV)
        lab_u8 = cv2.cvtColor(wb_img, cv2.COLOR_BGR2LAB)

        init_canopy = float(md.get("canopy_px") or (self.default_canopy_px * float(md.get("scale", 1.0) or 1.0)))
        bg_lab = _estimate_local_bg_lab(lab_u8, max(10.0, init_canopy))
        # Keep the median background as bytes. Only the differences need
        # signed precision, and the chromatic distance is reused below.
        da = np.subtract(lab_u8[:, :, 1], bg_lab[:, :, 1], dtype=np.float32)
        db = np.subtract(lab_u8[:, :, 2], bg_lab[:, :, 2], dtype=np.float32)
        dc_bg = cv2.magnitude(da, db, db)
        dl = np.subtract(lab_u8[:, :, 0], bg_lab[:, :, 0], dtype=np.float32)
        de_bg = cv2.magnitude(dl, dc_bg, dl)

        hh, ss, vv = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        # 河流高饱和 + 崖内深蓝水坑 + 外圈深蓝/暗海面 (H∈[92,125], S>=165, A<=130)；保留河东青色屋顶 (H=88, S=105, B=123)。
        water_mask = (
            ((hh >= 72) & (hh <= 122) & (ss >= 128) & (lab_u8[:, :, 1] <= 114))
            | ((hh >= 99) & (hh <= 115) & (ss >= 115) & (lab_u8[:, :, 2] <= 100))
            | ((hh >= 92) & (hh <= 125) & (ss >= 165) & (lab_u8[:, :, 1] <= 130))
        )
        near_w_7 = cv2.dilate(water_mask.astype(np.uint8), np.ones((7, 7), dtype=np.uint8)) > 0
        # 相对局部背景的负 a*：红棕树干与低饱和暖影被挡在树冠外，避免冠干粘连。
        green_leaf = (da <= -4.0) | ((hh >= 27) & (lab_u8[:, :, 1] <= 122))
        canopy_bool = valid_bool & (~water_mask) & (hh >= 24) & (hh <= 72) & (ss >= 54) & (vv >= 50) & ((dc_bg >= 11.0) | (de_bg >= 20.0)) & green_leaf
        del da, db, dl, de_bg, green_leaf
        if self.enable_seasonal_foliage:
            near_w = cv2.dilate(water_mask.astype(np.uint8), np.ones((15, 15), dtype=np.uint8)) > 0
            autumn_pink = (
                ((hh >= 12) & (hh <= 23) & (ss >= 105) & (vv >= 90) & (~near_w) & (dc_bg >= 28.0))
                | ((hh >= 152) & (ss >= 58) & (vv >= 95) & (dc_bg >= 24.0))
            )
            canopy_bool |= valid_bool & (~water_mask) & autumn_pink

        canopy_mask = cv2.morphologyEx(canopy_bool.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
        # The navigation grid is resampled independently from the camera.
        # On pitched scans its cell size severely underestimates mature crowns.
        unwarp = md.get("unwarp")
        planar = bool(md.get("planar_grid"))
        pitched = isinstance(unwarp, dict) and unwarp.get("model") == "spherical_pinhole_v2"
        if flat and "canopy_px" not in md:
            unit = float(md.get("tile_px") or 10.)
            crowns, optical = scan_crowns(
                pano_rect_bgr, valid_bool, unit / 10., planar=True, supplement=True, groups=True, observed=observed,
            )
        elif (planar or pitched) and "canopy_px" not in md:
            crowns, optical = detect_scan_crowns(pano_rect_bgr, valid_bool, float(md.get("scale", 1.0)), planar=planar)
        else:
            crowns, optical = [], 0.
        # Repeated faces can veto watershed fragments of roofs and piers,
        # without turning a single isolated fruit tree into a scale estimate.
        calibrated = not flat and bool(crowns) and (optical > 0 or len(crowns) >= 4)
        canopy_px = (optical if not flat else 0.) or self._estimate_canopy_scale(canopy_mask, md)
        a_ref = canopy_px * canopy_px

        # Touching crowns cannot simultaneously form a single building,
        # even when isolated pines elsewhere established optical scale.
        for crown in crowns:
            if not optical or crown.touching:
                x, y, w, h = crown.box
                canopy_mask[y:y+h, x:x+w] = 0

        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(canopy_mask, connectivity=8)
        compact_s: list[float] = []
        for idx in range(1, n_cc):
            x, y, bw, bh, area = (int(stats[idx, c]) for c in range(5))
            if not (0.55 * a_ref <= area <= 1.38 * a_ref) or min(bw, bh) < 6 or not (0.78 <= bw / float(bh) <= 1.28):
                continue
            sub_cm = labels[y : y + bh, x : x + bw] == idx
            if _contour_solidity(sub_cm.astype(np.uint8)) >= 0.89:
                compact_s.append(float(np.median(ss[y : y + bh, x : x + bw][sub_cm])))
        tree_s_med = float(np.median(compact_s)) if len(compact_s) >= 3 else None

        trees: list[TreeObject] = []
        buildings: list[BuildingObject] = []

        def _add_bldg(x: int, y: int, bw: int, bh: int, area: int, kind: str, mask_local: MaskBool | Frame | None = None) -> None:
            if not _passes_building_gate(area, bw, bh, a_ref, canopy_px):
                return
            b_mask, b_poly = capture_building_mask(mask_local, x, y) if mask_local is not None else (None, None)
            buildings.append(BuildingObject(f"bldg_{len(buildings)+1:04d}", x + bw * 0.5, y + bh * 0.5, (x, y, bw, bh), float(area), kind, mask=b_mask, polygon=b_poly))

        def fruit_spots(
            box: tuple[int, int, int, int], component: MaskBool | None = None,
        ) -> tuple[TreeSpecies, float, float]:
            # Retain the two-pixel halo, clipped at the actual image border.
            # An isolated component has no support beyond its bounding box.
            x, y, w, h = box
            x0, y0 = max(0, x-2), max(0, y-2)
            x1, y1 = min(w_img, x+w+2), min(h_img, y+h+2)
            if component is None:
                mask = canopy_bool[y0:y1, x0:x1]
            else:
                mask = np.zeros((y1-y0, x1-x0), dtype=bool)
                mask[y-y0:y-y0+h, x-x0:x-x0+w] = component
            return _score_fruit_spots(
                lab_u8[y0:y1, x0:x1], mask, canopy_px,
                combo_thresh=self.fruit_combo_thresh, da_thresh=self.fruit_da_thresh,
            )

        def _eval_single(
            component: MaskBool, bb: tuple[int, int, int, int], area_px: int, *, skip_trunk: bool = False,
        ) -> bool:
            x, y, bw, bh = bb
            if ((y <= 1 or y + bh >= h_img - 1) and bh < canopy_px * 0.78) or ((x <= 1 or x + bw >= w_img - 1) and bw < canopy_px * 0.78):
                return False
            filled = _fill_external_holes(component.astype(np.uint8))
            ar_lo = 0.72 / max(1.0, ys_comp)
            ar_hi = 1.35 + 0.10 * max(0.0, ys_comp - 1.0)
            if not (ar_lo <= bw / float(max(1, bh)) <= ar_hi):
                return False
            if not (0.50 * a_ref <= area_px <= 1.52 * a_ref):
                return False
            if _contour_solidity(filled) < (0.78 if skip_trunk else 0.88):
                return False
            if tree_s_med is not None and (float(np.median(ss[y:y+bh, x:x+bw][component])) - tree_s_med) >= 36.0:
                return False
            if _has_bright_roof_ridge(lab_u8, component, bb):
                return False
            if skip_trunk:
                trunk_dl = 36.0
            else:
                has_trunk, is_wall, trunk_dl = _detect_trunk_below(lab_u8, bg_lab, component, bb)
                if is_wall or not has_trunk:
                    return False

            if calibrated:
                # A convincing trunk can veto a building, but only complete
                # silhouettes establish tree positions on a calibrated scan.
                # Watershed fragments of roofs and hedges also pass this test.
                return True
            sp, combo, _ = fruit_spots(bb, component)
            ys_c, xs_c = np.nonzero(filled)
            cx = float(x) + float(xs_c.mean())
            cy = float(y) + float(ys_c.mean()) + bh * 0.12
            conf = min(0.99, max(0.55, 0.72 + 0.12 * min(1.5, abs(combo - self.fruit_combo_thresh)) + 0.08 * min(1.0, trunk_dl / 80.0)))
            trees.append(TreeObject(
                id=f"tree_{len(trees)+1:04d}", x=cx, y=cy, approach_x=cx,
                approach_y=min(float(h_img - 1), float(y + bh) + max(4.0, canopy_px * 0.35)),
                species=sp, has_fruit_now=(sp == "fruit"), confidence=conf,
                dot_score=combo, bbox=bb, detector=self.name,
            ))
            return True

        for idx in range(1, n_cc):
            x, y, bw, bh, area = (int(stats[idx, c]) for c in range(5))
            if area < max(36, int(round(0.45 * a_ref))):
                continue
            roi = np.s_[y:y+bh, x:x+bw]
            component = labels[roi] == idx
            high_sat = tree_s_med is not None and (float(np.median(ss[roi][component])) - tree_s_med) >= 36.0
            if area > 1.52 * a_ref or max(bw, bh) > 1.48 * canopy_px:
                ar_c = bw / float(max(1, bh))
                med_h_c = float(np.median(hh[roi][component]))
                if not high_sat:
                    parts = _try_split_cluster(component, canopy_px)
                    if parts:
                        # 竖排紧贴单树宽连片树冠：若最底端具备真实细暗树干且无宽墙/屋脊，允许上方被下棵树遮挡的子块免检树干。
                        vert_row_ok = False
                        if bh >= bw and bw <= 1.38 * canopy_px and bh >= 1.75 * canopy_px and 24.0 <= med_h_c <= 72.0:
                            if not _has_bright_roof_ridge(lab_u8, component, (x, y, bw, bh)):
                                b_tr, b_wall, _ = _detect_trunk_below(lab_u8, bg_lab, component, (x, y, bw, bh))
                                vert_row_ok = b_tr and (not b_wall)
                        n_ok = 0
                        for pm in parts:
                            pys, pxs = np.nonzero(pm)
                            px0, py0, px1, py1 = int(pxs.min()), int(pys.min()), int(pxs.max()) + 1, int(pys.max()) + 1
                            part = pm[py0:py1, px0:px1]
                            occluded_above = vert_row_ok and (py1 < bh - 2)
                            if _eval_single(part, (x + px0, y + py0, px1 - px0, py1 - py0), int(pxs.size), skip_trunk=occluded_above):
                                n_ok += 1
                        # 分水岭切分只要产出至少一棵通过全部单项校验的树，就保留这些树；
                        # 不再因同簇某个碎片（树干/木梯）失败而整簇回滚，否则真树会连同碎片一起被丢掉。
                        if n_ok > 0:
                            continue
                # 排除接缝截断小碎片/极亮反光块 (<0.90*a_ref)、极窄紫红崖影 (H>=150)、棕色木桥与孤立窄小棕色木桩。
                if area < 0.90 * a_ref:
                    continue
                if med_h_c >= 150.0 and min(bw, bh) <= max(14, int(round(0.75 * canopy_px))) and max(ar_c, 1.0 / max(1e-4, ar_c)) >= 2.2:
                    continue
                if (ar_c >= 3.2 and bh <= 14 and med_h_c <= 26.0) or (
                    10.0 <= med_h_c <= 26.0 and max(ar_c, 1.0 / max(1e-4, ar_c)) >= 2.4 and float(np.mean(near_w_7[roi][component])) > 0.20
                ) or (area < 1.25 * a_ref and med_h_c <= 22.0 and min(bw, bh) <= 24):
                    continue
                # 普通饱和度亮绿单/双棵树（接缝轻微拉伸或高曝光丢树干）：尝试回收为树且不误标为 building
                # （严格保留 high_sat 绿顶屋、暗角真屋 V<=130/L<=130、棕色广场屋 H<=26 与大木栈桥 area>>2.35*a_ref）。
                if (not high_sat) and (34.0 <= med_h_c <= 72.0) and area <= 2.35 * a_ref:
                    med_v_c = float(np.median(vv[roi][component]))
                    med_l_c = float(np.median(lab_u8[roi][:, :, 0][component]))
                    if med_v_c >= 175.0 and med_l_c >= 165.0 and not _has_bright_roof_ridge(lab_u8, component, (x, y, bw, bh)):
                        has_tr_c, is_wall_c, dl_c = _detect_trunk_below(lab_u8, bg_lab, component, (x, y, bw, bh))
                        if not is_wall_c:
                            if not calibrated and area <= 1.72 * a_ref and (0.58 <= ar_c <= 1.72) and has_tr_c:
                                sp_c, combo_c, _ = fruit_spots((x, y, bw, bh), component)
                                ys_c, xs_c = np.nonzero(component)
                                cx_c, cy_c = float(x) + float(xs_c.mean()), float(y) + float(ys_c.mean()) + bh * 0.12
                                conf_c = min(0.95, max(0.55, 0.68 + 0.08 * min(1.0, dl_c / 80.0)))
                                trees.append(TreeObject(
                                    id=f"tree_{len(trees)+1:04d}", x=cx_c, y=cy_c, approach_x=cx_c,
                                    approach_y=min(float(h_img - 1), float(y + bh) + max(4.0, canopy_px * 0.35)),
                                    species=sp_c, has_fruit_now=(sp_c == "fruit"), confidence=conf_c,
                                    dot_score=combo_c, bbox=(x, y, bw, bh), detector=self.name,
                                ))
                            continue
                _add_bldg(x, y, bw, bh, area, "green_roof" if high_sat else "building", component)
                continue

            if not _eval_single(component, (x, y, bw, bh), area):
                sol = _contour_solidity(component.astype(np.uint8))
                _, is_wall, _ = _detect_trunk_below(lab_u8, bg_lab, component, (x, y, bw, bh))
                if area >= 1.15 * a_ref and (high_sat or is_wall or sol < 0.88):
                    _add_bldg(x, y, bw, bh, area, "dome_roof" if (is_wall or sol < 0.88) else "green_roof", component)

        self._append_non_green_buildings(buildings, hsv, dc_bg, valid_bool, water_mask, canopy_bool, a_ref, lab_u8=lab_u8)

        if not calibrated and crowns:
            crowns = [c for c in crowns if not any(c.overlaps(t.bbox) for t in trees)]
        if crowns:
            buildings = [b for b in buildings if not any(c.overlaps(b.bbox) for c in crowns)]
            for crown in crowns:
                x, y, w, h = crown.box
                cx, cy = x + w * 0.5, y + h * 0.56
                sp, dot, _ = fruit_spots(crown.box)
                trees.append(TreeObject(
                    id="", x=cx, y=cy, approach_x=cx,
                    approach_y=min(float(h_img - 1), y + h + 0.35 * canopy_px),
                    species=crown.species, has_fruit_now=crown.species == sp == "fruit",
                    confidence=crown.confidence, dot_score=dot, bbox=crown.box,
                    detector="row_crown" if crown.touching else "scan_crown_v2" if optical else "local_crown",
                ))
        row_bin = max(8.0, canopy_px * 0.6)
        trees.sort(key=lambda t: (int(t.y // row_bin), t.x))
        for i, t in enumerate(trees, start=1):
            t.id = f"tree_{i:04d}"
        buildings.sort(key=lambda b: (int(b.y // row_bin), b.x))
        for i, b in enumerate(buildings, start=1):
            b.id = f"bldg_{i:04d}"

        return MapObjectResult(
            trees=trees, buildings=buildings, detector=self.name,
            meta={
                "canopy_px": round(canopy_px, 2), "a_ref": round(a_ref, 1),
                "tree_s_med": round(tree_s_med, 1) if tree_s_med is not None else None,
                "plain_count": sum(1 for t in trees if t.species == "plain"),
                "fruit_count": sum(1 for t in trees if t.species == "fruit"),
                "building_count": len(buildings), "white_balance": wb_meta,
            },
        )

    @staticmethod
    def _append_non_green_buildings(
        buildings: list[BuildingObject], hsv: Frame, dc_bg: Frame,
        valid_bool: MaskBool, water_mask: MaskBool, canopy_bool: MaskBool, a_ref: float,
        lab_u8: Frame | None = None,
    ) -> None:
        hh, ss, vv = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        lab_l = lab_u8[:, :, 0] if lab_u8 is not None else None
        lab_a = lab_u8[:, :, 1] if lab_u8 is not None else None
        lab_b = lab_u8[:, :, 2] if lab_u8 is not None else None
        near_w = cv2.dilate(water_mask.astype(np.uint8), np.ones((7, 7), dtype=np.uint8)) > 0
        other = (valid_bool & (~water_mask) & (~canopy_bool) & (ss >= 76) & (vv >= 75) & (dc_bg >= 15.0)).astype(np.uint8) * 255
        # 先闭运算弥合屋脊/天窗缝隙，再开运算去孤立噪点。
        other = cv2.morphologyEx(other, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
        other = cv2.morphologyEx(other, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
        n_cc, lbl, st, _ = cv2.connectedComponentsWithStats(other, connectivity=8)
        for i in range(1, n_cc):
            x, y, bw, bh, raw_area = (int(st[i, c]) for c in range(5))
            if raw_area < 1.2 * a_ref:
                continue
            ar = bw / float(max(1, bh))
            if not (0.32 <= ar <= 2.8):
                continue
            sub_cm = lbl[y : y + bh, x : x + bw] == i
            sub_filled = _fill_external_holes(sub_cm.astype(np.uint8))
            filled_area = int(np.count_nonzero(sub_filled))
            if filled_area < 1.8 * a_ref:
                continue
            med_h = float(np.median(hh[y : y + bh, x : x + bw][sub_cm]))
            med_s = float(np.median(ss[y : y + bh, x : x + bw][sub_cm]))
            med_v = float(np.median(vv[y : y + bh, x : x + bw][sub_cm]))
            fill_s = float(np.median(ss[y : y + bh, x : x + bw][sub_filled > 0]))
            med_l = float(np.median(lab_l[y : y + bh, x : x + bw][sub_cm])) if lab_l is not None else med_v
            med_a = float(np.median(lab_a[y : y + bh, x : x + bw][sub_cm])) if lab_a is not None else 128.0
            med_b = float(np.median(lab_b[y : y + bh, x : x + bw][sub_cm])) if lab_b is not None else 128.0
            # 过滤冬季雪地低饱和空心雪面、高亮阳光沙滩与冷蓝/紫蓝悬崖阴影（保留河东青屋 H=88, S=105, A=103, B=123 与广场棕青屋 AR=0.70）。
            if med_s < 48.0 or fill_s < 48.0:
                continue
            if 15.0 <= med_h <= 25.0 and med_v >= 205.0 and med_l >= 190.0 and med_s < 98.0:
                continue
            if med_h >= 100.0 and med_v >= 215.0 and med_a >= 118.0:
                continue
            # 紫蓝/冷蓝悬崖阴影（清 H=125, A=140, AR=1.145 与 H=108, AR=1.34；保留真广场棕青屋 H=105, A=129, AR<=1.0）。
            if 100.0 <= med_h <= 140.0 and med_a >= 125.0 and med_b <= 112.0 and (ar >= 1.05 or med_h >= 115.0 or med_a >= 134.0):
                continue
            near_ratio = float(np.mean(near_w[y : y + bh, x : x + bw][sub_cm]))
            # 跳过棕色木桥（细长横桥或紧贴水域棕条）与细长青色河岸反光带。
            if (ar >= 3.2 and bh <= 14 and med_h <= 26.0) or (10.0 <= med_h <= 26.0 and near_ratio > 0.25):
                continue
            if 72.0 <= med_h <= 122.0 and near_ratio > 0.45 and not (0.45 <= ar <= 2.2):
                continue
            if _contour_solidity(sub_filled) < 0.50 or not _passes_building_gate(filled_area, bw, bh, a_ref, math.sqrt(a_ref)):
                continue
            b_mask, b_poly = capture_building_mask(sub_filled, x, y)
            buildings.append(BuildingObject(f"bldg_{len(buildings)+1:04d}", x + bw * 0.5, y + bh * 0.5, (x, y, bw, bh), float(filled_area), "colored_roof", mask=b_mask, polygon=b_poly))


def _next_tree_id(used_ids: set[str]) -> str:
    idx = 1
    while f"tree_{idx:04d}" in used_ids:
        idx += 1
    tid = f"tree_{idx:04d}"
    used_ids.add(tid)
    return tid


def merge_objects_incremental(
    old_result: MapObjectResult, new_result: MapObjectResult,
    shift_xy: tuple[float, float] = (0.0, 0.0), match_radius_px: float = 18.0,
    *, keep_removed: bool = False, reserved_ids: frozenset[str] = frozenset(),
    registered_cell_px: int = 0, marked_ids: Collection[str] = (),
) -> MapObjectResult:
    """增量合并新旧岛屿物体清单（`old_xy + shift_xy` 对齐到 `new` 坐标系）。

    核心防退化规则：已知 `species == "fruit"` 的树在同位置若当日斑点消失，
    必须保留 `species="fruit"` 并置 `has_fruit_now=False`，同时继承原稳定 `id`。
    """
    sx, sy = float(shift_xy[0]), float(shift_xy[1])
    radius = max(1.0, float(match_radius_px))
    old_active = [t for t in old_result.trees if not t.removed]
    new_active = [t for t in new_result.trees if not t.removed]

    def trunk_agrees(old: TreeObject, new: TreeObject) -> bool:
        if not registered_cell_px or old.trunk is None or new.trunk is None:
            return True
        moved = (old.trunk[0]+sx, old.trunk[1]+sy)
        return math.dist(moved, new.trunk) <= registered_cell_px

    pairs = sorted(
        (d, oi, ni)
        for oi, ot in enumerate(old_active)
        for ni, nt in enumerate(new_active)
        if (d := math.hypot(nt.x - (ot.x + sx), nt.y - (ot.y + sy))) <= radius
        if not registered_cell_px or ot.id not in marked_ids or d <= registered_cell_px
        if trunk_agrees(ot, nt)
    )
    matched_old: set[int] = set()
    matched_new: dict[int, int] = {}
    if registered_cell_px:
        # Coordinates are measured in pixels. An alternative within one pixel
        # in either direction is unresolved, regardless of detection order.
        forward: dict[int, list[float]] = {}
        reverse: dict[int, list[float]] = {}
        for distance, oi, ni in pairs:
            forward.setdefault(oi, []).append(distance)
            reverse.setdefault(ni, []).append(distance)
        for distance, oi, ni in pairs:
            if all(options[0] == distance and (len(options) == 1 or options[1] > distance+1.)
                   for options in (forward[oi], reverse[ni])):
                matched_old.add(oi)
                matched_new[ni] = oi
    else:
        for _, oi, ni in pairs:
            if oi not in matched_old and ni not in matched_new:
                matched_old.add(oi)
                matched_new[ni] = oi

    # A shifted crown may straddle adjacent cells after relief correction.
    # Only reuse an ID for an isolated, overlapping pair on registered grids.
    if registered_cell_px:
        limit = 1.6 * registered_cell_px
        def near(a: TreeObject, b: TreeObject) -> bool:
            return math.hypot(a.x + sx - b.x, a.y + sy - b.y) <= limit
        for oi, ot in enumerate(old_active):
            if oi in matched_old or ot.id in marked_ids:
                continue
            choices = [(ni, nt) for ni, nt in enumerate(new_active) if near(ot, nt)]
            if len(choices) != 1:
                continue
            ni, nt = choices[0]
            if ni in matched_new or ot.species != nt.species or sum(near(t, nt) for t in old_active) != 1:
                continue
            if (abs(nt.x - ot.x - sx) >= (ot.bbox[2] + nt.bbox[2]) / 2 or
                    abs(nt.y - ot.y - sy) >= (ot.bbox[3] + nt.bbox[3]) / 2):
                continue
            if not trunk_agrees(ot, nt):
                continue
            matched_new[ni] = oi
            matched_old.add(oi)

    used_ids = {t.id for t in old_result.trees} | reserved_ids | set(marked_ids)
    merged: list[TreeObject] = []
    preserved_fruit = 0
    for ni, nt in enumerate(new_active):
        if ni in matched_new:
            ot = old_active[matched_new[ni]]
            if ot.species == "fruit" and nt.species == "plain":
                sp: TreeSpecies = "fruit"
                has_fruit = False
                preserved_fruit += 1
            else:
                sp = nt.species
                has_fruit = nt.has_fruit_now if nt.species == "fruit" else False
            merged.append(replace(nt, id=ot.id, species=sp, has_fruit_now=has_fruit, removed=False))
        else:
            merged.append(replace(nt, id=_next_tree_id(used_ids), removed=False))

    removed_ids: list[str] = []
    for oi, ot in enumerate(old_active):
        if oi not in matched_old:
            removed_ids.append(ot.id)
            if keep_removed:
                merged.append(replace(
                    ot, x=ot.x + sx, y=ot.y + sy, approach_x=ot.approach_x + sx, approach_y=ot.approach_y + sy,
                    trunk=(ot.trunk[0] + sx, ot.trunk[1] + sy) if ot.trunk else None, removed=True,
                ))

    meta = dict(new_result.meta)
    meta.update({
        "plain_count": sum(t.species == "plain" and not t.removed for t in merged),
        "fruit_count": sum(t.species == "fruit" and not t.removed for t in merged),
        "building_count": len(new_result.buildings),
        "merged_from_old": len(old_active), "matched_count": len(matched_new),
        "added_count": len(new_active) - len(matched_new), "removed_ids": removed_ids,
        "preserved_fruit_count": preserved_fruit, "shift_xy": [round(sx, 2), round(sy, 2)],
    })
    return MapObjectResult(trees=merged, buildings=list(new_result.buildings), detector=new_result.detector, meta=meta)


__all__ = [
    "BuildingObject",
    "ClassicalVoxelObjectDetector",
    "MapObjectDetector",
    "MapObjectResult",
    "TreeObject",
    "TreeSpecies",
    "merge_objects_incremental",
    "render_diagnostic_overlay",
]
