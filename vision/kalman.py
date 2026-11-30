"""轻量卡尔曼滤波：状态 [cx, cy, vx, vy, w, h]，匀速模型。

为什么电赛车上必须要有它：
1. 检测框本身在抖，直接拿框中心做 PID 会把抖动放大成云台嗡鸣；
2. 视觉链路有 30~80ms 延迟，用速度外推可以补掉一部分滞后；
3. 目标短暂遮挡时还能"盲跟"几帧，不至于一丢就复位。

这里只用了 6 维状态，比 SORT 原版的 7 维（带面积比）更好懂，效果足够。
"""
from __future__ import annotations

from typing import Optional

import numpy as np


class BoxKalman:
    def __init__(self, cx: float, cy: float, w: float, h: float,
                 accel_noise: float = 150.0, meas_noise: float = 6.0):
        self.x = np.array([[cx], [cy], [0.0], [0.0], [w], [h]], dtype=np.float64)
        # 速度方差必须给得很大：新轨迹根本不知道目标往哪走，
        # 给 100 的话滤波器会"坚信"目标静止，要 20 帧才追上 600px/s，
        # 这 20 帧里 IoU 早就掉到 0，跟踪就断成一条条新 ID 了。
        self.P = np.diag([10.0, 10.0, 1e4, 1e4, 10.0, 10.0]).astype(np.float64)
        self.H = np.zeros((4, 6))
        self.H[0, 0] = self.H[1, 1] = self.H[2, 4] = self.H[3, 5] = 1.0
        self.R = np.eye(4) * (meas_noise ** 2)
        self.accel = float(accel_noise)
        self._I = np.eye(6)
        self.last_dt = 0.0

    def predict(self, dt: float) -> np.ndarray:
        dt = max(1e-3, min(float(dt), 0.5))
        self.last_dt = dt
        F = self._I.copy()
        F[0, 2] = dt
        F[1, 3] = dt

        # 白噪声加速度模型
        q = self.accel ** 2
        dt2, dt3, dt4 = dt * dt, dt ** 3, dt ** 4
        Q = np.zeros((6, 6))
        for i, j in ((0, 2), (1, 3)):
            Q[i, i] = dt4 * q / 4.0
            Q[i, j] = Q[j, i] = dt3 * q / 2.0
            Q[j, j] = dt2 * q
        Q[4, 4] = Q[5, 5] = (self.accel * dt) ** 2

        self.x = F @ self.x
        self.P = F @ self.P @ F.T + Q
        return self.state

    def update(self, cx: float, cy: float, w: float, h: float) -> np.ndarray:
        z = np.array([[cx], [cy], [w], [h]], dtype=np.float64)
        S = self.H @ self.P @ self.H.T + self.R
        K = self.P @ self.H.T @ np.linalg.inv(S)
        self.x = self.x + K @ (z - self.H @ self.x)
        self.P = (self._I - K @ self.H) @ self.P
        return self.state

    @property
    def state(self) -> np.ndarray:
        return self.x.ravel()

    @property
    def center(self) -> np.ndarray:
        return self.x[0:2, 0]

    @property
    def velocity(self) -> np.ndarray:
        """像素/秒。"""
        return self.x[2:4, 0]

    @property
    def size(self) -> np.ndarray:
        return np.abs(self.x[4:6, 0])

    def project(self, t_sec: float) -> np.ndarray:
        """按当前速度外推 t_sec 秒后的中心点（用于补偿链路延迟）。"""
        return self.center + self.velocity * float(t_sec)