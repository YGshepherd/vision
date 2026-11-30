"""颜色分析：HSV / LAB 双通道投票。

为什么不是直接用 YOLO 的类别名判断颜色？
    类别名是训练集里的标签，换个光照、换个物料就可能翻车；
    颜色是物理量，用阈值判断可解释、可现场标定、出错时知道改哪里。

为什么要双通道投票？
    HSV 对光照变化敏感（V 通道随亮度整体漂移），LAB 的 a/b 只跟色度有关；
    但 LAB 在低照度下噪声更大。两者一致时才给结论，不一致就报 UNKNOWN，
    这比"猜一个"更安全——云台/机械臂宁可不动，也不要乱动。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .config import ColorCfg


@dataclass
class ColorResult:
    name: str = "UNKNOWN"
    dominant: Optional[str] = None
    confident: bool = False
    ratios: Dict[str, float] = None
    valid_pixels: int = 0

    def __post_init__(self):
        if self.ratios is None:
            self.ratios = {}


def _split_range(r) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
    """支持 (lo1,lo2,lo3,hi1,hi2,hi3) 或 ((lo...),(hi...)) 两种写法。"""
    if len(r) == 2 and hasattr(r[0], "__len__"):
        return tuple(r[0]), tuple(r[1])
    if len(r) == 6:
        return tuple(r[:3]), tuple(r[3:])
    raise ValueError("颜色阈值格式错误: %r" % (r,))


def _apply_morph(mask: np.ndarray, kernel: np.ndarray, open_iters: int, close_iters: int) -> np.ndarray:
    if open_iters > 0:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=open_iters)
    if close_iters > 0:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=close_iters)
    return mask


def masks_for(space_img: np.ndarray, ranges: List[Tuple[int, ...]]) -> np.ndarray:
    """一组阈值区间 -> 二值掩码（多区间取并集，红色需要两段）。"""
    acc = np.zeros(space_img.shape[:2], dtype=np.uint8)
    for r in ranges:
        lo, hi = _split_range(r)
        # 注意：传 tuple 比传 numpy 数组快一倍以上（OpenCV 走标量路径）
        acc |= cv2.inRange(space_img, tuple(int(x) for x in lo), tuple(int(x) for x in hi))
    return acc


class ColorAnalyzer:
    def __init__(self, cfg: ColorCfg):
        self.cfg = cfg
        k = max(1, int(cfg.morph_kernel))
        k = k if k % 2 == 1 else k + 1
        self.kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))

    # ---------- 色彩空间（每帧只转一次，别在每个颜色里重复转） ----------
    def spaces(self, frame_bgr: np.ndarray) -> Dict[str, np.ndarray]:
        out = {}
        if self.cfg.mode in ("hsv", "fused"):
            out["hsv"] = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        if self.cfg.mode in ("lab", "fused"):
            out["lab"] = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2LAB)
        return out

    def mask_from_spaces(self, spaces: Dict[str, np.ndarray], color: str) -> np.ndarray:
        cfg = self.cfg
        masks = []
        if "hsv" in spaces:
            masks.append(masks_for(spaces["hsv"], cfg.ranges_hsv.get(color, [])))
        if "lab" in spaces:
            masks.append(masks_for(spaces["lab"], cfg.ranges_lab.get(color, [])))
        if not masks:
            return np.zeros(next(iter(spaces.values())).shape[:2], dtype=np.uint8)
        m = masks[0]
        for extra in masks[1:]:
            m = cv2.bitwise_and(m, extra) if cfg.mode == "fused" else cv2.bitwise_or(m, extra)
        return _apply_morph(m, self.kernel, cfg.open_iters, cfg.close_iters)

    def color_mask(self, frame_bgr: np.ndarray, color: str) -> np.ndarray:
        return self.mask_from_spaces(self.spaces(frame_bgr), color)

    # ---------- 区域内颜色占比 ----------
    def analyze(self, frame_bgr: np.ndarray, mask: Optional[np.ndarray] = None) -> ColorResult:
        cfg = self.cfg
        total = cv2.countNonZero(mask) if mask is not None else frame_bgr.shape[0] * frame_bgr.shape[1]
        if total <= 0:
            return ColorResult()
        spaces = self.spaces(frame_bgr)
        hsv_ratios = self._ratios(spaces["hsv"], cfg.ranges_hsv, mask) if "hsv" in spaces else None
        lab_ratios = self._ratios(spaces["lab"], cfg.ranges_lab, mask) if "lab" in spaces else None

        if cfg.mode == "hsv":
            return self._decide(hsv_ratios, total)
        if cfg.mode == "lab":
            return self._decide(lab_ratios, total)

        h = self._decide(hsv_ratios, total)
        l = self._decide(lab_ratios, total)
        merged = {k: 0.5 * (h.ratios.get(k, 0.0) + l.ratios.get(k, 0.0))
                  for k in set(h.ratios) | set(l.ratios)}
        if h.dominant and h.dominant == l.dominant:
            return ColorResult(h.dominant, h.dominant, True, merged, total)
        return ColorResult("UNKNOWN", None, False, merged, total)

    def _ratios(self, space_img: np.ndarray, ranges: Dict[str, list],
                mask: Optional[np.ndarray]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        total = cv2.countNonZero(mask) if mask is not None else space_img.shape[0] * space_img.shape[1]
        if total <= 0:
            return {k: 0.0 for k in ranges}
        for name, rng in ranges.items():
            if not rng:
                out[name] = 0.0
                continue
            m = masks_for(space_img, rng)
            if mask is not None:
                m = cv2.bitwise_and(m, mask)
            out[name] = float(cv2.countNonZero(m)) / float(total)
        return out

    def _decide(self, ratios: Optional[Dict[str, float]], valid: int) -> ColorResult:
        if not ratios:
            return ColorResult()
        best = max(ratios, key=ratios.get)
        ok = ratios[best] >= self.cfg.min_ratio and valid >= self.cfg.min_pixels
        return ColorResult(best if ok else "UNKNOWN", best if ok else None, ok, ratios, valid)