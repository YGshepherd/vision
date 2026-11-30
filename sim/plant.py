"""被控对象：二轴云台（或小车差速转向）的速度环模型。

真实舵机云台可以近似成一阶惯性 + 1~2 帧纯延迟：
    omega_dot = (omega_cmd - omega) / tau
    theta_dot = omega
纯延迟用队列模拟——它正是"调大 Kp 就开始震荡"的元凶，
在仿真里把延迟调大，你就能提前看到现场会发生什么。
"""
from __future__ import annotations

import math
from collections import deque


class Gimbal:
    def __init__(self, tau: float = 0.035, delay_frames: int = 2,
                 max_rate_dps: float = 240.0, dead_zone_dps: float = 1.0):
        self.tau = tau
        self.delay_frames = max(0, int(delay_frames))
        self.max_rate = max_rate_dps
        self.dead_zone = dead_zone_dps
        self.pan = 0.0          # rad
        self.tilt = 0.0
        self.omega_yaw = 0.0    # deg/s
        self.omega_pitch = 0.0
        self._q_yaw = deque()
        self._q_pitch = deque()

    def step(self, dt: float, yaw_cmd: float, pitch_cmd: float) -> None:
        yaw_cmd = _apply_dead_zone(_clamp(yaw_cmd, self.max_rate), self.dead_zone)
        pitch_cmd = _apply_dead_zone(_clamp(pitch_cmd, self.max_rate), self.dead_zone)
        self._q_yaw.append(yaw_cmd)
        self._q_pitch.append(pitch_cmd)
        if len(self._q_yaw) > self.delay_frames:
            y = self._q_yaw.popleft()
            p = self._q_pitch.popleft()
        else:
            y = p = 0.0

        a = 1.0 - math.exp(-dt / max(1e-4, self.tau))
        self.omega_yaw += (y - self.omega_yaw) * a
        self.omega_pitch += (p - self.omega_pitch) * a
        self.pan += math.radians(self.omega_yaw) * dt
        self.tilt += math.radians(self.omega_pitch) * dt

    @property
    def pan_deg(self) -> float:
        return math.degrees(self.pan)

    @property
    def tilt_deg(self) -> float:
        return math.degrees(self.tilt)


def _clamp(v: float, lim: float) -> float:
    return max(-lim, min(lim, v))


def _apply_dead_zone(v: float, dz: float) -> float:
    return 0.0 if abs(v) < dz else v