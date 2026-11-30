"""瞄准控制：像素误差 -> 角度误差 -> 云台/小车角速度指令。

几个现场经验：
1. 用 atan 而不是线性比例换算角度，边缘不会过冲（广角镜头尤其明显）；
2. 微分项必须低通，否则检测抖动会被放大成云台"嗡嗡"；
3. 死区必须有，0.05~0.1° 的死区能消掉 90% 的静止抖动；
4. 加速度限幅保护舵机/步进，别让指令从 +240 直接跳到 -240。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Tuple

from .config import ControlCfg
from .stability import State, TargetStatus


@dataclass
class AimCommand:
    ex_deg: float = 0.0
    ey_deg: float = 0.0
    yaw_rate: float = 0.0      # deg/s，正=向右转
    pitch_rate: float = 0.0    # deg/s，正=向上转
    valid: bool = False
    search: bool = False
    target: Optional[Tuple[float, float]] = None


class AimController:
    def __init__(self, cfg: ControlCfg):
        self.cfg = cfg
        self.fx = 1.0
        self.fy = 1.0
        self._prev_e: Optional[Tuple[float, float]] = None
        self._d_lp = [0.0, 0.0]
        self._integral = [0.0, 0.0]
        self._last_yaw = 0.0
        self._last_pitch = 0.0
        self._size = (0, 0)

    def set_frame_size(self, w: int, h: int) -> None:
        if (w, h) == self._size:
            return
        self._size = (w, h)
        hfov = math.radians(self.cfg.hfov_deg)
        self.fx = (w / 2.0) / math.tan(hfov / 2.0)
        vfov = 2.0 * math.atan(math.tan(hfov / 2.0) * h / float(w))
        self.fy = (h / 2.0) / math.tan(vfov / 2.0)

    def pixel_to_deg(self, du: float, dv: float) -> Tuple[float, float]:
        return (math.degrees(math.atan2(du, self.fx)),
                math.degrees(math.atan2(dv, self.fy)))

    def update(self, status: TargetStatus, t: float, dt: float) -> AimCommand:
        cfg = self.cfg
        dt = max(1e-4, min(dt, 0.2))
        w, h = self._size
        if status.track is None or status.aim is None:
            self._prev_e = None
            self._integral = [0.0, 0.0]
            self._last_yaw *= 0.8
            self._last_pitch *= 0.8
            return AimCommand(search=(status.state == State.SEARCHING),
                              yaw_rate=self._last_yaw, pitch_rate=self._last_pitch)

        tr = status.track
        u, v = status.aim
        # 链路延迟补偿：按卡尔曼速度把目标点往前推 lead_ms
        if cfg.use_lead and cfg.lead_ms > 0:
            px, py = tr.project(cfg.lead_ms / 1000.0)
            u, v = px, py

        du = u - w / 2.0
        dv = v - h / 2.0
        ex, ey = self.pixel_to_deg(du, dv)

        # 死区
        if abs(ex) < cfg.deadband_deg:
            ex = 0.0
        else:
            ex -= math.copysign(cfg.deadband_deg, ex)
        if abs(ey) < cfg.deadband_deg:
            ey = 0.0
        else:
            ey -= math.copysign(cfg.deadband_deg, ey)

        d_ex = d_ey = 0.0
        if self._prev_e is not None:
            d_ex = (ex - self._prev_e[0]) / dt
            d_ey = (ey - self._prev_e[1]) / dt
        a = cfg.d_lpf_alpha
        self._d_lp[0] = a * d_ex + (1 - a) * self._d_lp[0]
        self._d_lp[1] = a * d_ey + (1 - a) * self._d_lp[1]
        self._prev_e = (ex, ey)

        # 目标角速度前馈（deg/s）
        vx, vy = tr.velocity
        ff_yaw = math.degrees(math.atan2(vx, self.fx))
        ff_pitch = math.degrees(math.atan2(vy, self.fy))

        gain = 1.0 if status.valid else 0.5

        # 积分项：匀速运动时 P 控制必然有 v/kp 的固定滞后，积分把它消掉。
        # 遮挡/丢失时必须停积分，否则误差会在"看不见"的时候越积越大，
        # 目标一出现就猛甩一下——这是云台炸机的经典原因。
        if status.valid:
            self._integral[0] = _clamp(self._integral[0] + ex * dt, cfg.i_clamp)
            self._integral[1] = _clamp(self._integral[1] + ey * dt, cfg.i_clamp)
        else:
            self._integral[0] *= 0.9
            self._integral[1] *= 0.9

        yaw = gain * (cfg.kp * ex + cfg.ki * self._integral[0] + cfg.kd * self._d_lp[0]) \
            + cfg.ff_gain * ff_yaw
        pitch = gain * (cfg.kp * ey + cfg.ki * self._integral[1] + cfg.kd * self._d_lp[1]) \
            + cfg.ff_gain * ff_pitch

        yaw = _slew(_clamp(yaw, cfg.max_rate_dps), self._last_yaw, 2400.0 * dt)
        pitch = _slew(_clamp(pitch, cfg.max_rate_dps), self._last_pitch, 2400.0 * dt)
        self._last_yaw, self._last_pitch = yaw, pitch

        return AimCommand(ex_deg=ex, ey_deg=ey, yaw_rate=yaw, pitch_rate=pitch,
                          valid=status.valid, target=(u, v))


def _clamp(v: float, lim: float) -> float:
    return max(-lim, min(lim, v))


def _slew(target: float, current: float, max_delta: float) -> float:
    d = target - current
    if d > max_delta:
        d = max_delta
    elif d < -max_delta:
        d = -max_delta
    return current + d