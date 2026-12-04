"""纸面坐标 ↔ 云台角度 ↔ 激光落点。

前提（和你在对接里确认过的方案一致）：
    相机与激光同轴、一起装在二轴云台上，所以「相机看到哪」就是「激光打到哪」。

核心模型（忽略镜头畸变，够用）：
    参考姿态（θ=0, φ=0，也就是标定那一刻）下，纸面点 P 的像素是 (u0, v0)；
    云台转到 (θ, φ) 后，同一世界点在画面里的位置变成
        u = cx + f·tan(atan((u0-cx)/f) - θ)
        v = cy + f·tan(atan((v0-cy)/f) - φ)
    反过来，要让 P 落在画面正中（激光正对 P），需要
        θ = atan((u0-cx)/f),  φ = atan((v0-cy)/f)

于是：
    paper_to_angle(X,Y)  —— 纸面 mm → 云台绝对角度（相对标定姿态）
    angle_to_paper(θ,φ)  —— 云台角度 → 激光在纸上的落点 mm
两者互为逆运算，单元测试里可以互相校验。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from .paper import PaperCalib


@dataclass
class Mount:
    """相机-云台几何参数。"""
    fx: float = 800.0            # 焦距（像素）
    fy: float = 800.0
    cx: float = 640.0            # 主点
    cy: float = 360.0
    yaw_offset_deg: float = 0.0  # 激光相对相机光轴的固定偏差（标定后填）
    pitch_offset_deg: float = 0.0

    @staticmethod
    def from_fov(width: int, height: int, hfov_deg: float) -> "Mount":
        hfov = math.radians(hfov_deg)
        fx = (width / 2.0) / math.tan(hfov / 2.0)
        vfov = 2.0 * math.atan(math.tan(hfov / 2.0) * height / float(width))
        fy = (height / 2.0) / math.tan(vfov / 2.0)
        return Mount(fx=fx, fy=fy, cx=width / 2.0, cy=height / 2.0)

    @staticmethod
    def from_intrinsics(mtx) -> "Mount":
        """直接用棋盘格标出来的内参矩阵建 Mount。

        from_fov 假设了正方形像素、光轴正中；实测这颗镜头 fx=612 / fy=650 差 5.8%，
        用内参就不会有这个偏差，而且配上去畸变后，画面边缘的角度也准。
        """
        m = np.asarray(mtx, dtype=np.float64)
        return Mount(fx=float(m[0, 0]), fy=float(m[1, 1]),
                     cx=float(m[0, 2]), cy=float(m[1, 2]))


class PaperTargeter:
    """把「纸面坐标」翻译成「云台该转多少度」。"""

    def __init__(self, calib: PaperCalib, mount: Mount,
                 yaw0_deg: float = 0.0, pitch0_deg: float = 0.0,
                 calib_file=None):
        self.calib = calib
        self.mount = mount
        # 标定时刻云台的绝对角度（有编码器时直接读；没有就记 0 作基准）
        self.yaw0 = yaw0_deg
        self.pitch0 = pitch0_deg
        # 相机内参 / 激光同轴偏差 / 网格补偿：有 calib.json 就自动生效
        self.calib_file = calib_file
        self.grid = getattr(calib_file, "grid", None)
        if calib_file is not None:
            mount.yaw_offset_deg = calib_file.laser.dyaw_deg
            mount.pitch_offset_deg = calib_file.laser.dpitch_deg

    # ---------- 纸面 → 角度 ----------
    def paper_to_angle(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        if self.grid is not None and getattr(self.grid, "ready", False):
            x_mm, y_mm = self.grid.apply(x_mm, y_mm)
        u, v = self.calib.to_pixel(x_mm, y_mm)
        return self.pixel_to_angle(u, v)

    def pixel_to_angle(self, u: float, v: float) -> Tuple[float, float]:
        m = self.mount
        yaw = math.degrees(math.atan2(u - m.cx, m.fx)) + self.yaw0 + m.yaw_offset_deg
        pitch = math.degrees(math.atan2(v - m.cy, m.fy)) + self.pitch0 + m.pitch_offset_deg
        return yaw, pitch

    # ---------- 角度 → 纸面 ----------
    def angle_to_paper(self, yaw_deg: float, pitch_deg: float) -> Tuple[float, float]:
        u, v = self.angle_to_pixel(yaw_deg, pitch_deg)
        return self.calib.to_paper(u, v)

    def angle_to_pixel(self, yaw_deg: float, pitch_deg: float) -> Tuple[float, float]:
        m = self.mount
        dy = math.radians(yaw_deg - self.yaw0 - m.yaw_offset_deg)
        dp = math.radians(pitch_deg - self.pitch0 - m.pitch_offset_deg)
        return m.cx + m.fx * math.tan(dy), m.cy + m.fy * math.tan(dp)

    # ---------- 当前姿态下，画面中心看到纸面的哪个点 ----------
    def view_center_paper(self, yaw_deg: float, pitch_deg: float) -> Tuple[float, float]:
        return self.angle_to_paper(yaw_deg, pitch_deg)

    # ---------- 小工具 ----------
    def in_paper(self, x_mm: float, y_mm: float, margin_mm: float = 0.0) -> bool:
        from .paper import paper_corner_mm
        pts = paper_corner_mm(self.calib_hint())
        xmin, xmax = pts[:, 0].min() + margin_mm, pts[:, 0].max() - margin_mm
        ymin, ymax = pts[:, 1].min() + margin_mm, pts[:, 1].max() - margin_mm
        return xmin <= x_mm <= xmax and ymin <= y_mm <= ymax

    def calib_hint(self):
        """给 in_paper 用的纸面尺寸（从标定信息里推不出就用默认 A4）。"""
        from .config import PaperCfg
        return getattr(self, "_paper_cfg", None) or PaperCfg()

    def set_paper_cfg(self, cfg) -> None:
        self._paper_cfg = cfg


def angle_error_deg(a_meas: float, a_ref: float) -> float:
    """角度差，归一到 ±180°。"""
    d = (a_meas - a_ref + 180.0) % 360.0 - 180.0
    return d