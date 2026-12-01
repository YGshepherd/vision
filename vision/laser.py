"""激光光斑检测。

为什么要检测光斑：
    打靶/画图时，纸就在画面里，光斑也在。能看见光斑就能直接测「打偏了多少」，
    于是标定（同轴偏差、网格补偿）和赛前自检都不需要尺子。

难点：405nm 蓝紫光斑在 1.5 m 外只有 3~5 px，很容易被当成噪点。
做法：不打「颜色阈值」的主意，而是找「比周围蓝得多、亮得多」的那个小团，
      用加权质心拿到亚像素中心（约 0.3 px ≈ 0.4 mm）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np


@dataclass
class Spot:
    u: float
    v: float
    area: int
    score: float


def score_map(frame: np.ndarray) -> np.ndarray:
    """蓝紫光斑的响应图：B 高、G/R 低的像素得分高。

    相机对 405nm 响应弱，很多模组会把它拍成「蓝偏紫」，
    用 2B-G-R 比单纯 B 通道稳。
    """
    b, g, r = cv2.split(frame.astype(np.int16))
    s = 2 * b - g - r
    # 过曝成白点时 2B-G-R 会掉到 0，用「比邻域亮」再补一档
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    bright = gray.astype(np.int16) - cv2.GaussianBlur(gray, (0, 0), 9).astype(np.int16)
    s = np.maximum(s, bright * 2)
    return np.clip(s, 0, 255).astype(np.uint8)


def detect_spot(frame: np.ndarray, roi: Optional[np.ndarray] = None,
                min_score: int = 24) -> Optional[Spot]:
    s = score_map(frame)
    if roi is not None:
        s = cv2.bitwise_and(s, s, mask=roi)
    peak = int(s.max())
    if peak < min_score:
        return None
    th = max(min_score, int(peak * 0.55))
    mask = (s >= th).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None

    best, best_key = None, None
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < 2 or area > 0.01 * s.size:      # 太小是噪点，太大是反光/灯
            continue
        comp = (lab == i)
        wsum = float(s[comp].sum())
        if wsum <= 0:
            continue
        key = wsum / max(1, area)                 # 平均强度高的优先
        if best_key is None or key > best_key:
            best_key, best = key, i
    if best is None:
        return None

    comp = (lab == best).astype(np.float32)
    w = s.astype(np.float32) * comp
    ys, xs = np.nonzero(comp)
    wsum = float(w[ys, xs].sum())
    if wsum <= 0:
        return None
    u = float((w[ys, xs] * xs).sum() / wsum)
    v = float((w[ys, xs] * ys).sum() / wsum)
    return Spot(u, v, int(stats[best, cv2.CC_STAT_AREA]), float(peak))


def spot_in_paper(frame: np.ndarray, calib, roi: Optional[np.ndarray] = None,
                  min_score: int = 24) -> Optional[Tuple[float, float, Spot]]:
    """返回 (纸面 x_mm, y_mm, 光斑)。calib 是 paper.PaperCalib。"""
    sp = detect_spot(frame, roi, min_score)
    if sp is None:
        return None
    x, y = calib.to_paper(sp.u, sp.v)
    return x, y, sp


def draw_spot(frame: np.ndarray, spot: Optional[Spot], text: str = "") -> np.ndarray:
    out = frame.copy()
    if spot is not None:
        u, v = int(round(spot.u)), int(round(spot.v))
        cv2.circle(out, (u, v), 12, (0, 255, 0), 1, cv2.LINE_AA)
        cv2.drawMarker(out, (u, v), (0, 255, 0), cv2.MARKER_CROSS, 8, 1)
        cv2.putText(out, "spot(%.1f,%.1f) a=%d" % (spot.u, spot.v, spot.area),
                    (u + 10, v - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1)
    if text:
        cv2.putText(out, text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1)
    return out