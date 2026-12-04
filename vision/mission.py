"""任务层：把「纸面航点」编译成「云台角度时间序列」，再按 100 Hz 播放出去。

三层职责要分清，出问题时才知道该改哪：
    trajectory.py  生成纸面 mm 航点（图形本身，和硬件无关）
    mission.py     航点 → 角度，重采样、加减速、可行性检查   ← 本文件
    gcode.py       角度 → `$G` 帧 → 串口                    ← 帧格式与传输

为什么必须开环播放（而不是像跟踪那样闭环）：
    规则要求正弦 T=1~2 s、一个周期内走完，即 0.5~1 Hz 的运动；
    视觉只有 30 fps，闭环必然滞后一帧以上。仿真里 30 ms 滞后就让 A=30 mm 的正弦偏 4.8 mm，
    而判定线是 5 mm。所以这里把整条轨迹算好、按时间轴匀速播，误差只取决于标定。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from . import gcode
from .config import PaperCfg
from .targeting import PaperTargeter
from .trajectory import Plan, circle_plan, sine_plan, target_points

# 赛题图 2 的角点编号从「左下」起：P1 左下、P2 右下、P3 右上、P4 左上。
# paper_corner_mm() 是按图像顺序 左上/右上/右下/左下 返回的（单应要用那个顺序），
# 所以打靶下发前在这里换一次编号——顺序错了裁判看到的是反着打的。
P_ORDER = (3, 2, 1, 0)


@dataclass
class Compiled:
    """编译好的角度轨迹：等间隔采样，可直接按时间下标播放。"""
    name: str
    mode: int
    rate_hz: float
    t: np.ndarray
    yaw: np.ndarray
    pitch: np.ndarray
    laser: np.ndarray
    approach_s: float = 0.0
    ref_x: Optional[np.ndarray] = None    # 同一时刻"本该画在哪"（纸面 mm）
    ref_y: Optional[np.ndarray] = None

    @property
    def duration(self) -> float:
        return float(self.t[-1]) if len(self.t) else 0.0

    def sample(self, t: float) -> Tuple[float, float, bool]:
        if len(self.t) == 0:
            return 0.0, 0.0, False
        yaw = float(np.interp(t, self.t, self.yaw))
        pitch = float(np.interp(t, self.t, self.pitch))
        i = int(np.searchsorted(self.t, t, side="right")) - 1
        i = max(0, min(len(self.laser) - 1, i))
        return yaw, pitch, bool(self.laser[i])

    def stats(self) -> Dict[str, float]:
        """最大角速度/角加速度，用来判断步进电机会不会失步。"""
        if len(self.t) < 3:
            return {"v_yaw": 0.0, "v_pitch": 0.0, "a_yaw": 0.0, "a_pitch": 0.0}
        dt = 1.0 / self.rate_hz
        vy = np.gradient(self.yaw, dt)
        vp = np.gradient(self.pitch, dt)
        ay = np.gradient(vy, dt)
        ap = np.gradient(vp, dt)
        return {
            "v_yaw": float(np.abs(vy).max()), "v_pitch": float(np.abs(vp).max()),
            "a_yaw": float(np.abs(ay).max()), "a_pitch": float(np.abs(ap).max()),
        }


def _smoothstep(s: float) -> float:
    s = min(1.0, max(0.0, s))
    return s * s * (3.0 - 2.0 * s)


def compile_plan(plan: Plan, targeter: PaperTargeter, mode: Optional[int] = None,
                 start_xy: Tuple[float, float] = (0.0, 0.0),
                 approach_s: float = 0.6, rate_hz: float = 200.0) -> Compiled:
    """航点 → 等间隔角度序列。

    start_xy 是「开画前云台大致对着纸面哪个点」，通常是纸心 (0,0)。
    加一段 approach_s 的缓入，避免第一帧就要求电机从静止猛跳到起点——
    起步那一跳最容易失步，而且会让起点偏几毫米。
    插值在**角度空间**做：电机转的是角度，不是纸面毫米。
    """
    if mode is None:
        mode = gcode.NAME_MODE.get(plan.name, gcode.MODE_TARGET)
    wps = plan.waypoints
    if not wps:
        raise ValueError("空轨迹")

    w_t = np.array([w.t for w in wps], dtype=np.float64)
    ang = np.array([targeter.paper_to_angle(w.x, w.y) for w in wps], dtype=np.float64)
    laser = np.array([bool(w.laser) for w in wps])
    # 意图坐标：用来事后核对"指令角度反算回纸面"和"本想画的位置"差多少
    ref_x = np.array([w.x for w in wps], dtype=np.float64)
    ref_y = np.array([w.y for w in wps], dtype=np.float64)
    # 允许输入的时间轴从非零开始，统一平移到 0
    w_t = w_t - w_t[0] + approach_s

    total = float(w_t[-1])
    n = max(2, int(round(total * rate_hz)) + 1)
    grid = np.arange(n, dtype=np.float64) / rate_hz
    if grid[-1] < total:
        grid = np.append(grid, total)

    yaw = np.interp(grid, w_t, ang[:, 0])
    pitch = np.interp(grid, w_t, ang[:, 1])
    rx = np.interp(grid, w_t, ref_x)
    ry = np.interp(grid, w_t, ref_y)
    lz = np.zeros(len(grid), dtype=bool)
    for i, t in enumerate(grid):
        if t < approach_s:
            lz[i] = False
        else:
            idx = int(np.searchsorted(w_t, t, side="right")) - 1
            lz[i] = laser[max(0, min(len(laser) - 1, idx))]

    if approach_s > 1e-6:
        s0 = np.array(targeter.paper_to_angle(*start_xy), dtype=np.float64)
        m = grid < approach_s
        k = np.array([_smoothstep(v / approach_s) for v in grid[m]])
        yaw[m] = s0[0] + (yaw[m] - s0[0]) * k
        pitch[m] = s0[1] + (pitch[m] - s0[1]) * k
        rx[m] = start_xy[0] + (rx[m] - start_xy[0]) * k
        ry[m] = start_xy[1] + (ry[m] - start_xy[1]) * k

    return Compiled(plan.name, mode, rate_hz, grid, yaw, pitch, lz, approach_s, rx, ry)


def make_plan(mode: str, paper: PaperCfg, amplitude_mm: float = 20.0,
              period_s: float = 1.5, radius_mm: float = 50.0,
              circle_period_s: float = 8.0, cycles: int = 2,
              dwell_s: float = 0.25, travel_s: float = 0.35,
              lead_in_s: float = 0.35) -> Plan:
    """按赛题参数生成轨迹。纸张固定竖放，坐标系原点在纸心。

    正弦和画圆的周期是两回事：正弦 T 必须在 1~2 s（规则硬性），
    画圆给 50 s 上限，取 8 s 一圈既稳又来得及（速度 2~6 cm/s）。

    lead_in_s：绘图前激光关闭的预跑段，只对正弦/画圆生效。
    没有它，云台从静止起步的那几十毫秒会画歪开头（实测闭合差 3.5 mm）。
    """
    from .paper import paper_corner_mm

    m = mode.lower()
    if m in ("target", "targets", "dart"):
        # 赛题图 2 的编号：P1 左下 → P2 右下 → P3 右上 → P4 左上（逆时针）。
        # paper_corner_mm() 返回的是 左上,右上,右下,左下，按 P_ORDER 取就是 P1..P4。
        return target_points(paper_corner_mm(paper)[list(P_ORDER)],
                             dwell_s=dwell_s, travel_s=travel_s)
    if m == "sine":
        return sine_plan(amplitude_mm, period_s, cycles=cycles, lead_in_s=lead_in_s)
    if m == "circle":
        return circle_plan(radius_mm, period_s=circle_period_s, lead_in_s=lead_in_s)
    raise ValueError("未知模式：%s（可选 target / sine / circle）" % mode)


class MissionRunner:
    """按固定频率把编译好的轨迹播出去。

    播放用的是 perf_counter 绝对时间轴，不是"睡 10 ms"——
    后者误差会累积，T=1 s 的正弦播到第 2 个周期就已经不是 1 s 了。
    """

    def __init__(self, compiled: Compiled, sink, rate_hz: float = 100.0,
                 start_delay_s: float = 0.0, hold_s: float = 0.25,
                 lead_s: float = 0.0) -> None:
        self.c = compiled
        self.sink = sink
        self.rate_hz = rate_hz
        self.start_delay_s = start_delay_s
        self.hold_s = hold_s
        # 时间前馈：指令按 t+lead_s 采样，等链路延时过去，电机正好走到该到的位置。
        # 延时可以量（$S 回传里对比指令与实际角度），这里留默认 50 ms。
        self.lead_s = lead_s

    def run(self, on_frame=None, stop=None) -> Dict[str, float]:
        period = 1.0 / self.rate_hz
        seq = 0
        t0 = time.perf_counter() + self.start_delay_s
        total = self.c.duration + self.hold_s
        late = 0
        while True:
            now = time.perf_counter()
            if now < t0 + seq * period:
                time.sleep(min(period, t0 + seq * period - now))
                continue
            if now - (t0 + seq * period) > period:
                late += 1
            t = now - t0
            if t > total:
                break
            if stop is not None and stop.is_set():
                break
            if t <= self.c.duration:
                yaw, pitch, laser = self.c.sample(min(self.c.duration, t + self.lead_s))
            else:                       # 收尾：停在终点，激光关
                yaw, pitch, _ = self.c.sample(self.c.duration)
                laser = False
            self.sink.send(seq, self.c.mode, yaw, pitch, laser)
            if on_frame is not None:
                on_frame(t, yaw, pitch, laser)
            seq += 1
        self.sink.send(seq + 1, gcode.MODE_HOME, yaw, pitch, False)
        return {"frames": seq, "elapsed": time.perf_counter() - t0,
                "late": late, "rate": self.rate_hz}


def verify_geometry(compiled: Compiled, targeter: PaperTargeter) -> Dict[str, float]:
    """把指令角度反算回纸面，和"本想画在哪"比，得到纯几何误差（mm）。

    没有网格补偿时应该≈0（只剩 0.01° 的量化，1.5 m 外是 0.26 mm）；
    有补偿时残留量就是补偿后的实际精度。
    """
    if compiled.ref_x is None:
        return {"max_mm": 0.0, "rms_mm": 0.0}
    m = compiled.t >= compiled.approach_s
    if not m.any():
        return {"max_mm": 0.0, "rms_mm": 0.0}
    pts = np.array([targeter.angle_to_paper(y, p)
                    for y, p in zip(compiled.yaw[m], compiled.pitch[m])], dtype=np.float64)
    err = np.hypot(pts[:, 0] - compiled.ref_x[m], pts[:, 1] - compiled.ref_y[m])
    return {"max_mm": float(err.max()), "rms_mm": float(np.sqrt((err ** 2).mean()))}


def trace_error(compiled: Compiled, targeter: PaperTargeter,
                actual: List[Tuple[float, float, float, bool]],
                settle_s: float = 0.3) -> Dict[str, float]:
    """用虚拟云台/实机回传的角度算"实际落点"相对意图的偏差（mm）。

    只统计激光点亮的样本：没点亮的时候偏多少都无所谓，规则只看画出来的线。
    开头 settle_s 秒不计——起步那一段本来就在追赶。
    """
    if compiled.ref_x is None or not actual:
        return {"n": 0, "max_mm": 0.0, "rms_mm": 0.0}
    t_ref = compiled.t
    errs = []
    for t, yaw, pitch, laser in actual:
        if not laser or t < settle_s:
            continue
        x, y = targeter.angle_to_paper(yaw, pitch)
        i = int(np.clip(np.searchsorted(t_ref, t), 0, len(t_ref) - 1))
        errs.append(math.hypot(x - compiled.ref_x[i], y - compiled.ref_y[i]))
    if not errs:
        return {"n": 0, "max_mm": 0.0, "rms_mm": 0.0}
    a = np.array(errs)
    return {"n": len(a), "max_mm": float(a.max()), "rms_mm": float(np.sqrt((a ** 2).mean())),
            "p95_mm": float(np.percentile(a, 95))}