"""标定数据：相机内参、激光同轴偏差、纸面网格补偿。

三件事一起解决「打得准」：
    相机内参   —— 去掉镜头畸变（1.5m 外边缘能差 5~10mm，是大头）
    同轴偏差   —— 相机看到中心，激光却偏几毫米，标一次存成常量
    网格补偿   —— 用实测落点拟合二次多项式，把残余系统误差也吃掉

产物统一存到 config/calib.json，运行时一行 CalibFile.load() 就都拿到了。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np


# ---------------------------------------------------------------- 相机内参
@dataclass
class CameraCalib:
    mtx: np.ndarray = field(default_factory=lambda: np.eye(3))
    dist: np.ndarray = field(default_factory=lambda: np.zeros(5))
    size: Tuple[int, int] = (0, 0)
    rms: float = 0.0

    def undistort(self, img: np.ndarray) -> np.ndarray:
        if self.mtx is None or self.size == (0, 0):
            return img
        return cv2.undistort(img, self.mtx, self.dist, None, self.mtx)

    def to_dict(self) -> dict:
        return {"mtx": self.mtx.tolist(), "dist": self.dist.ravel().tolist(),
                "size": list(self.size), "rms": float(self.rms)}

    @staticmethod
    def from_dict(d: dict) -> "CameraCalib":
        return CameraCalib(np.array(d["mtx"], float),
                           np.array(d["dist"], float).reshape(1, -1),
                           tuple(d.get("size", (0, 0))), float(d.get("rms", 0.0)))


def calibrate_camera(images: Sequence[np.ndarray], cols: int, rows: int,
                     square_mm: float) -> CameraCalib:
    """张正友标定。cols/rows 是棋盘格「内角点」数，不是格子数。"""
    objp = np.zeros((rows * cols, 3), np.float32)
    objp[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2) * square_mm
    obj_pts, img_pts = [], []
    size = None
    for img in images:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        size = gray.shape[::-1]
        ok, corners = cv2.findChessboardCorners(gray, (cols, rows), None)
        if not ok:
            continue
        corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1),
                                   (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01))
        obj_pts.append(objp)
        img_pts.append(corners)
    if len(obj_pts) < 6:
        raise ValueError("有效棋盘图只有 %d 张，至少 6 张（建议 15 张以上、多角度）" % len(obj_pts))
    rms, mtx, dist, _, _ = cv2.calibrateCamera(obj_pts, img_pts, size, None, None)
    return CameraCalib(mtx, dist, size, float(rms))


# ---------------------------------------------------------------- 同轴偏差
@dataclass
class LaserOffset:
    """激光相对相机光轴的固定偏差（角度）。"""
    dyaw_deg: float = 0.0
    dpitch_deg: float = 0.0
    residual_px: float = 0.0

    def to_dict(self) -> dict:
        return {"dyaw_deg": self.dyaw_deg, "dpitch_deg": self.dpitch_deg,
                "residual_px": self.residual_px}

    @staticmethod
    def from_dict(d: dict) -> "LaserOffset":
        return LaserOffset(float(d.get("dyaw_deg", 0.0)), float(d.get("dpitch_deg", 0.0)),
                           float(d.get("residual_px", 0.0)))


# ---------------------------------------------------------------- 网格补偿
class GridComp:
    """纸面 (x,y) → 修正量 (dx,dy) 的二次多项式。

    数据来自标定：打一组已知点，测实际落点，误差 = 实际 - 目标，
    拟合后使用时把目标点先减去误差，等于「提前反向偏一点」。
    """

    def __init__(self, order: int = 2, scale_mm: float = 100.0):
        self.order = int(order)
        self.scale = float(scale_mm)
        self.cx: Optional[np.ndarray] = None
        self.cy: Optional[np.ndarray] = None

    # ---- 基函数 ----
    def _design(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        x = np.asarray(x, float) / self.scale
        y = np.asarray(y, float) / self.scale
        cols = [np.ones_like(x), x, y]
        if self.order >= 2:
            cols += [x * x, x * y, y * y]
        if self.order >= 3:
            cols += [x ** 3, x * x * y, x * y * y, y ** 3]
        return np.stack(cols, axis=-1)

    def fit(self, x, y, dx, dy) -> float:
        """dx,dy 是「实测落点 − 目标点」的误差（mm）。返回拟合残差 RMS。"""
        A = self._design(np.asarray(x, float), np.asarray(y, float))
        self.cx, *_ = np.linalg.lstsq(A, np.asarray(dx, float), rcond=None)
        self.cy, *_ = np.linalg.lstsq(A, np.asarray(dy, float), rcond=None)
        pred = self._design(np.asarray(x, float), np.asarray(y, float)) @ np.stack(
            [self.cx, self.cy], axis=1)
        resid = np.hypot(pred[:, 0] - dx, pred[:, 1] - dy)
        return float(np.sqrt(np.mean(resid ** 2)))

    def apply(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        """把「想打到的点」换算成「该下达的点」：目标减去预测误差。"""
        if self.cx is None:
            return x_mm, y_mm
        a = self._design(np.array([x_mm], float), np.array([y_mm], float))[0]
        return x_mm - float(a @ self.cx), y_mm - float(a @ self.cy)

    @property
    def ready(self) -> bool:
        return self.cx is not None and self.cy is not None

    def to_dict(self) -> dict:
        return {"order": self.order, "scale_mm": self.scale,
                "cx": None if self.cx is None else self.cx.tolist(),
                "cy": None if self.cy is None else self.cy.tolist()}

    @staticmethod
    def from_dict(d: dict) -> "GridComp":
        g = GridComp(int(d.get("order", 2)), float(d.get("scale_mm", 100.0)))
        if d.get("cx"):
            g.cx = np.array(d["cx"], float)
            g.cy = np.array(d["cy"], float)
        return g


# ---------------------------------------------------------------- 汇总
@dataclass
class CalibFile:
    camera: CameraCalib = field(default_factory=CameraCalib)
    laser: LaserOffset = field(default_factory=LaserOffset)
    grid: GridComp = field(default_factory=GridComp)

    @staticmethod
    def load(path: str) -> "CalibFile":
        if not os.path.exists(path):
            return CalibFile()
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return CalibFile(
            CameraCalib.from_dict(d["camera"]) if d.get("camera") else CameraCalib(),
            LaserOffset.from_dict(d["laser"]) if d.get("laser") else LaserOffset(),
            GridComp.from_dict(d["grid"]) if d.get("grid") else GridComp(),
        )

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"camera": self.camera.to_dict(), "laser": self.laser.to_dict(),
                       "grid": self.grid.to_dict()}, f, ensure_ascii=False, indent=2)

    def apply_grid(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        return self.grid.apply(x_mm, y_mm) if self.grid.ready else (x_mm, y_mm)