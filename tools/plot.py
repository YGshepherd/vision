"""极简图表：不依赖 matplotlib（现场少装一个包少一个坑）。"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

Series = Tuple[str, Sequence[float], Sequence[float], Tuple[int, int, int]]


def line_chart(path: str, series: List[Series], title: str, xlabel: str, ylabel: str,
               size: Tuple[int, int] = (960, 380), ylim: Optional[Tuple[float, float]] = None,
               refs: Optional[List[Tuple[float, str]]] = None) -> None:
    w, h = size
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    ml, mr, mt, mb = 70, 20, 46, 46
    pw, ph = w - ml - mr, h - mt - mb

    xs_all = [x for _, x, _, _ in series if len(x)]
    ys_all = [y for _, _, y, _ in series if len(y)]
    if not xs_all:
        cv2.imwrite(path, img)
        return
    x0 = min(min(x) for x in xs_all)
    x1 = max(max(x) for x in xs_all)
    if ylim is None:
        y0 = min(min(y) for y in ys_all)
        y1 = max(max(y) for y in ys_all)
        pad = max(0.05, (y1 - y0) * 0.12)
        y0, y1 = y0 - pad, y1 + pad
    else:
        y0, y1 = ylim
    if x1 - x0 < 1e-9:
        x1 = x0 + 1
    if y1 - y0 < 1e-9:
        y1 = y0 + 1

    def px(x):
        return int(ml + (x - x0) / (x1 - x0) * pw)

    def py(y):
        return int(mt + ph - (y - y0) / (y1 - y0) * ph)

    cv2.rectangle(img, (ml, mt), (ml + pw, mt + ph), (235, 235, 235), -1)
    for i in range(6):
        yy = mt + int(ph * i / 5)
        cv2.line(img, (ml, yy), (ml + pw, yy), (255, 255, 255), 1)
        val = y1 - (y1 - y0) * i / 5
        cv2.putText(img, "%.2f" % val, (6, yy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (90, 90, 90), 1)
    for i in range(7):
        xx = ml + int(pw * i / 6)
        cv2.line(img, (xx, mt), (xx, mt + ph), (255, 255, 255), 1)
        val = x0 + (x1 - x0) * i / 6
        cv2.putText(img, "%.1f" % val, (xx - 12, mt + ph + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (90, 90, 90), 1)

    if refs:
        for yv, _ in refs:
            cv2.line(img, (ml, py(yv)), (ml + pw, py(yv)), (200, 200, 220), 1, cv2.LINE_4)
    if y0 <= 0 <= y1:
        cv2.line(img, (ml, py(0)), (ml + pw, py(0)), (120, 120, 120), 1)

    for label, xs, ys, color in series:
        pts = np.array([[px(x), py(y)] for x, y in zip(xs, ys)], dtype=np.int32)
        if len(pts) >= 2:
            cv2.polylines(img, [pts], False, color, 2, cv2.LINE_AA)

    cv2.putText(img, title, (ml, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (30, 30, 30), 1, cv2.LINE_AA)
    cv2.putText(img, xlabel, (ml + pw - 60, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (90, 90, 90), 1)
    cv2.putText(img, ylabel, (6, mt - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (90, 90, 90), 1)

    lx, ly = ml + 12, mt + 16
    for i, (label, _, _, color) in enumerate(series):
        yy = ly + i * 20
        cv2.line(img, (lx, yy), (lx + 26, yy), color, 3)
        cv2.putText(img, label, (lx + 32, yy + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (40, 40, 40), 1)

    cv2.imwrite(path, img)