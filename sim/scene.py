"""仿真场景：不用摄像头也能把整条链路跑起来。

作用有三个：
1. 没有硬件时验证代码逻辑（比赛前一晚改代码，第二天才不会翻车）；
2. 用"真值"量化控制器性能——真实摄像头下你只知道像素误差，
   不知道真正的角度误差和超调；
3. 复现遮挡、同色干扰、亮度漂移这些现场很难复现的情况。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import cv2
import numpy as np


@dataclass
class WorldObject:
    name: str
    color_bgr: Tuple[int, int, int]
    radius: float
    path: str = "lissajous"
    phase: float = 0.0
    scale: float = 1.0
    static_angle: Tuple[float, float] = (0.0, 0.0)
    kind: str = "ball"

    def angles(self, t: float) -> Tuple[float, float]:
        """返回该物体的真实方位角/俯仰角（弧度）。"""
        if self.path == "lissajous":
            ax = math.radians(17.0) * math.sin(2 * math.pi * t / 6.4 + self.phase)
            ay = math.radians(6.5) * math.sin(2 * math.pi * t / 4.1 + self.phase * 1.7)
            return ax, ay
        if self.path == "circle":
            ax = math.radians(12.0) * math.cos(2 * math.pi * t / 9.0 + self.phase)
            ay = math.radians(5.0) * math.sin(2 * math.pi * t / 9.0 + self.phase)
            return ax, ay
        return self.static_angle


class Scene:
    def __init__(self, width: int = 960, height: int = 540, hfov_deg: float = 62.0,
                 seed: int = 7, noise: float = 2.5, flicker: float = 0.06):
        self.w, self.h = width, height
        self.cx, self.cy = width / 2.0, height / 2.0
        hfov = math.radians(hfov_deg)
        self.fx = (width / 2.0) / math.tan(hfov / 2.0)
        self.fy = (height / 2.0) / math.tan(hfov / 2.0)
        self.rng = np.random.default_rng(seed)
        self.noise = noise
        self.flicker = flicker
        self.objects: List[WorldObject] = [
            # 主目标：红色小球，做李萨如运动
            WorldObject("target", (40, 40, 220), 22.0, "lissajous", 0.0),
            # 干扰 1：绿色小方块，静止、面积更小（考验"只认指定颜色"）
            WorldObject("decoy", (60, 200, 60), 17.0, "static", 0.0,
                        static_angle=(math.radians(24.0), math.radians(-13.0))),
            # 干扰 2：另一个颜色的移动目标
            WorldObject("blue", (215, 90, 40), 16.0, "circle", 1.2),
            # 干扰 3：浅色块，容易被误检
            WorldObject("pale", (150, 150, 150), 14.0, "static", 0.0,
                        static_angle=(math.radians(-27.0), math.radians(-12.0))),
        ]
        self.occlusion = (7.0, 7.45)   # 秒；这段时间主目标被遮挡

    def project(self, ax: float, ay: float, pan: float, tilt: float) -> Tuple[float, float, float]:
        dx, dy = ax - pan, ay - tilt
        u = self.cx + self.fx * math.tan(dx)
        v = self.cy + self.fy * math.tan(dy)
        # 距离变化带来的尺度变化（±8%），逼真一点点
        scale = 1.0 + 0.08 * math.sin(3.0 * ax)
        return u, v, scale

    def target_uv(self, t: float, pan: float, tilt: float) -> Tuple[float, float]:
        ax, ay = self.objects[0].angles(t)
        u, v, _ = self.project(ax, ay, pan, tilt)
        return u, v

    def render(self, t: float, pan: float = 0.0, tilt: float = 0.0) -> np.ndarray:
        img = np.full((self.h, self.w, 3), 38, dtype=np.uint8)
        # 桌面纹理：淡网格，给形态学一点真实噪声
        for x in range(0, self.w, 80):
            cv2.line(img, (x, 0), (x, self.h), (52, 52, 52), 1)
        for y in range(0, self.h, 80):
            cv2.line(img, (0, y), (self.w, y), (52, 52, 52), 1)

        drawables = []
        for obj in self.objects:
            ax, ay = obj.angles(t)
            if abs(ax - pan) > 1.0 or abs(ay - tilt) > 0.9:
                continue
            u, v, scale = self.project(ax, ay, pan, tilt)
            drawables.append((obj, u, v, scale))
        drawables.sort(key=lambda d: -d[3])

        for obj, u, v, scale in drawables:
            r = max(4, int(round(obj.radius * scale)))
            c = obj.color_bgr
            if obj.kind == "square":
                cv2.rectangle(img, (int(u - r), int(v - r)), (int(u + r), int(v + r)), c, -1)
            else:
                cv2.circle(img, (int(round(u)), int(round(v))), r, c, -1, cv2.LINE_AA)
                # 高光，让阈值分割不至于太"完美"
                cv2.circle(img, (int(u - r * 0.3), int(v - r * 0.3)), max(2, r // 4),
                           tuple(min(255, int(x * 1.45)) for x in c), -1, cv2.LINE_AA)

        if self.occlusion[0] <= t <= self.occlusion[1]:
            u, v = self.target_uv(t, pan, tilt)
            cv2.rectangle(img, (int(u - 34), 0), (int(u + 34), self.h), (120, 122, 118), -1)
            cv2.rectangle(img, (int(u - 34), 0), (int(u + 34), self.h), (95, 97, 94), 2)

        if self.flicker > 0:
            gain = 1.0 + self.flicker * math.sin(2 * math.pi * 1.7 * t)
            img = np.clip(img.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        if self.noise > 0:
            noise = self.rng.normal(0.0, self.noise, img.shape)
            img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
        return img

    def truth(self, t: float) -> Dict[str, Tuple[float, float]]:
        return {o.name: o.angles(t) for o in self.objects}