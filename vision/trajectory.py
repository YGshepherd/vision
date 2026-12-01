"""绘图轨迹生成：打靶点 / 正弦 / 圆，统一成「时间 → 纸面坐标」的航点序列。

规则里的三个任务，本质都是「按时间给出一串纸面坐标」：
    四点打靶：P1→P2→P3→P4，每点停留一会儿，激光瞬时开关
    正弦：y = A·sin(2πt/T)，2 个周期
    圆：  (R·cosθ, R·sinθ)，θ 从 0 到 2π，**含终点**才能闭合

航点用纸面 mm 表示，再由 targeting.PaperTargeter 转成云台角度，
这样上层完全不碰像素和角度，改图形只改这里。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np


@dataclass
class Waypoint:
    t: float          # 相对开始的秒数
    x: float          # 纸面 mm
    y: float
    laser: bool = True


@dataclass
class Plan:
    name: str
    waypoints: List[Waypoint]

    @property
    def duration(self) -> float:
        return self.waypoints[-1].t if self.waypoints else 0.0

    def sample(self, t: float) -> Optional[Waypoint]:
        """按时间插值（角度空间插值在外面做，这里给纸面插值兜底）。"""
        if not self.waypoints:
            return None
        if t <= 0:
            w = self.waypoints[0]
            return Waypoint(0.0, w.x, w.y, w.laser)
        for a, b in zip(self.waypoints, self.waypoints[1:]):
            if a.t <= t <= b.t:
                span = max(1e-6, b.t - a.t)
                k = (t - a.t) / span
                return Waypoint(t, a.x + (b.x - a.x) * k, a.y + (b.y - a.y) * k,
                                a.laser and b.laser)
        w = self.waypoints[-1]
        return Waypoint(t, w.x, w.y, w.laser)


def target_points(corners_mm: np.ndarray, dwell_s: float = 0.25,
                  travel_s: float = 0.35, inset_mm: float = 8.0) -> Plan:
    """四点打靶：P1→P2→P3→P4，每点停留 dwell_s，激光只在停留段点亮。

    向内缩 inset_mm：光斑直径最大 5mm，打在内角容易一半压在胶布上，
    往里让 8mm 仍在 10mm 判定圆内，且完全落在感光纸上。
    """
    pts = np.asarray(corners_mm, dtype=np.float64)
    c = pts.mean(axis=0)
    dirs = pts - c
    norm = np.linalg.norm(dirs, axis=1, keepdims=True)
    pts_in = pts - dirs / np.maximum(norm, 1e-6) * inset_mm

    wps: List[Waypoint] = []
    t = 0.0
    for i, (x, y) in enumerate(pts_in):
        if i > 0:
            wps.append(Waypoint(t, x, y, False))     # 移过去，激光关
            t += travel_s
        wps.append(Waypoint(t, x, y, False))         # 到位
        t += 0.02
        wps.append(Waypoint(t, x, y, True))          # 点亮 dwell
        t += dwell_s
        wps.append(Waypoint(t, x, y, False))         # 灭（停留不足 0.5s，符合规则）
        t += 0.02
    return Plan("targets", wps)


def sine_plan(amplitude_mm: float, period_s: float, cycles: int = 2,
              span_per_period_mm: float = 40.0, rate_hz: float = 200.0) -> Plan:
    """以纸面中心为原点，画 cycles 个周期的正弦波。

    横轴跨度题目没规定，这里每周期 40mm（2 个周期共 80mm，A4 内宽 190mm 放得下）。
    幅值 A 是「波峰到零电平」，所以 y = A·sin(...)，不是 ±A/2。
    """
    if amplitude_mm <= 0 or period_s <= 0:
        raise ValueError("幅值和周期必须为正")
    total = period_s * cycles
    n = max(16, int(total * rate_hz))
    x0 = -span_per_period_mm * cycles / 2.0
    wps: List[Waypoint] = []
    for i in range(n + 1):
        t = total * i / n
        x = x0 + span_per_period_mm * (t / period_s)
        y = amplitude_mm * math.sin(2 * math.pi * t / period_s)
        wps.append(Waypoint(t, x, y, True))
    return Plan("sine", wps)


def circle_plan(radius_mm: float, period_s: float = 8.0,
                rate_hz: float = 200.0, start_deg: float = 90.0) -> Plan:
    """以纸面中心为圆心画闭合圆。

    采样包含终点（i=n 时回到起点），保证「从起点开始、回到起点正好画完」。
    """
    if radius_mm <= 0 or period_s <= 0:
        raise ValueError("半径和周期必须为正")
    n = max(24, int(period_s * rate_hz))
    a0 = math.radians(start_deg)
    wps: List[Waypoint] = []
    for i in range(n + 1):
        t = period_s * i / n
        ang = a0 + 2 * math.pi * i / n
        wps.append(Waypoint(t, radius_mm * math.cos(ang), radius_mm * math.sin(ang), True))
    return Plan("circle", wps)


def dwell_markers(plan: Plan, min_hold_s: float = 0.2) -> List[Tuple[float, float]]:
    """找出激光点亮的停留区间 [起, 止]，用来核对「单点停留 ≥0.2s」的判定。"""
    wps = plan.waypoints
    holds: List[Tuple[float, float]] = []
    i = 0
    while i < len(wps):
        if not wps[i].laser:
            i += 1
            continue
        j = i
        # 连续同位置的点亮航点
        while (j + 1 < len(wps) and wps[j + 1].laser
               and abs(wps[j + 1].x - wps[j].x) < 1e-6
               and abs(wps[j + 1].y - wps[j].y) < 1e-6):
            j += 1
        if j + 1 < len(wps):
            end = wps[j + 1].t
            if not (abs(wps[j + 1].x - wps[j].x) < 1e-6
                    and abs(wps[j + 1].y - wps[j].y) < 1e-6):
                end = wps[j].t          # 下一点位置不同，说明到此就灭了
        else:
            end = wps[j].t
        holds.append((wps[i].t, end))
        i = j + 1
    return [(a, b) for a, b in holds if b - a >= min_hold_s]