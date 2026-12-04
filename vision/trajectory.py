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
from typing import List, Optional, Tuple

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


def _smooth(s: float) -> float:
    """最小急动度（smoothstep）：两端速度为 0、加速度也连续。

    用线性插值走点会让速度在起点/终点突变，加速度是无穷大——
    直驱俯仰轴最怕这个，实测会把该点的落点甩出去 10 mm 以上。
    """
    s = min(1.0, max(0.0, s))
    return s * s * (3.0 - 2.0 * s)


def target_points(corners_mm: np.ndarray, dwell_s: float = 0.25,
                  travel_s: float = 0.35, inset_mm: float = 3.0,
                  settle_s: float = 0.12, rate_hz: float = 200.0) -> Plan:
    """四点打靶：P1→P2→P3→P4，每点停留 dwell_s，激光只在停留段点亮。

    inset_mm 是**每个坐标轴方向**往纸心缩的距离（不是沿对角线），为什么这么定：
        判定是「光斑中心到角点 D ≤ 10mm」，光斑直径 ≤5mm。
        · 正好打在内角：半个光斑压在黑胶布上，烧不出痕迹，只剩半个点；
        · 要光斑整个落在感光纸上，光斑中心离胶布每条内边都得 ≥ 光斑半径 2.5mm。
          沿对角线缩是错的：A4 内框 190×277，角平分线不在 45°，
          缩 4mm 在水平方向只让出 2.26mm，光斑照样压边。
        · inset 本身算进 D：inset=8 时只剩 2mm 容错，标定残差 3mm 就判没中（8+3>10）。
    取 3mm：每边让出 3mm（光斑半径 2.5，余 0.5mm），
    实际 D = 3×√2 ≈ 4.2mm，留给标定误差的余量 5.8mm。

    settle_s：到位后先等一小会儿再点激光。云台是"指令到位"不是"物理到位"，
    编码器闭环还要几十毫秒才真正停稳；不等就点，光斑会从几个毫米外滑进判定圈。
    """
    pts = np.asarray(corners_mm, dtype=np.float64)
    c = pts.mean(axis=0)
    # 朝纸心方向：每个轴各自缩 inset_mm，矩形内角这样才是"每边等距"
    step = np.sign(pts - c) * float(inset_mm)
    pts_in = pts - step

    wps: List[Waypoint] = []
    t = 0.0
    cur = None
    for i, (x, y) in enumerate(pts_in):
        if i > 0 and cur is not None:
            n = max(2, int(travel_s * rate_hz))
            x0, y0 = cur
            for k in range(1, n + 1):
                s = k / n
                e = _smooth(s)
                wps.append(Waypoint(t + travel_s * s,
                                    x0 + (x - x0) * e, y0 + (y - y0) * e, False))
            t += travel_s
        wps.append(Waypoint(t, x, y, False))         # 到位
        t += settle_s
        wps.append(Waypoint(t, x, y, True))          # 稳住了才点亮
        t += dwell_s
        wps.append(Waypoint(t, x, y, False))         # 灭（停留 < 0.5s，符合规则）
        t += 0.02
        cur = (x, y)
    return Plan("targets", wps)


def sine_plan(amplitude_mm: float, period_s: float, cycles: int = 2,
              span_per_period_mm: float = 40.0, rate_hz: float = 200.0,
              lead_in_s: float = 0.0) -> Plan:
    """以纸面中心为原点，画 cycles 个周期的正弦波。

    横轴跨度题目没规定，这里每周期 40mm（2 个周期共 80mm，A4 内宽 190mm 放得下）。
    幅值 A 是「波峰到零电平」，所以 y = A·sin(...)，不是 ±A/2。

    lead_in_s：激光关闭的预跑段。云台从静止起步跟不上正弦的初速度，
    先把前 lead_in_s 秒跑完（不点激光），到达起点时已经匀速，画出来的才是纯正弦。
    """
    if amplitude_mm <= 0 or period_s <= 0:
        raise ValueError("幅值和周期必须为正")
    total = period_s * cycles
    n = max(16, int(total * rate_hz))
    n_lead = max(0, int(lead_in_s * rate_hz))
    x0 = -span_per_period_mm * cycles / 2.0
    wps: List[Waypoint] = []
    for i in range(-n_lead, n + 1):
        t = period_s * i / n
        x = x0 + span_per_period_mm * (t / period_s)
        y = amplitude_mm * math.sin(2 * math.pi * t / period_s)
        wps.append(Waypoint(t, x, y, i >= 0))
    return Plan("sine", wps)


def circle_plan(radius_mm: float, period_s: float = 8.0,
                rate_hz: float = 200.0, start_deg: float = 90.0,
                lead_in_s: float = 0.0) -> Plan:
    """以纸面中心为圆心画闭合圆。

    采样包含终点（i=n 时回到起点），保证「从起点开始、回到起点正好画完」。
    lead_in_s：激光关闭的预跑段，让云台在起点就已经有正确的切向速度。
    """
    if radius_mm <= 0 or period_s <= 0:
        raise ValueError("半径和周期必须为正")
    n = max(24, int(period_s * rate_hz))
    n_lead = max(0, int(lead_in_s * rate_hz))
    a0 = math.radians(start_deg)
    wps: List[Waypoint] = []
    for i in range(-n_lead, n + 1):
        t = period_s * i / n
        ang = a0 + 2 * math.pi * i / n
        wps.append(Waypoint(t, radius_mm * math.cos(ang),
                            radius_mm * math.sin(ang), i >= 0))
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