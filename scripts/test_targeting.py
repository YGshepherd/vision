"""几何链路验证：纸面 → 角度 → 激光落点，到底准不准。

    run.cmd scripts\\test_targeting.py

四个实验：
    A 自洽性：paper→angle→paper 往返误差（只应剩量化误差）
    B 检测噪声灵敏度：角点抖动 ±1.5px 时，落点偏多少
    C 云台跟随滞后：正弦/圆在 τ=30ms 滞后下的形状误差
    D 打靶时序：四点是否满足「停留 ≥0.2s」「5 秒内完成」
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config                                   # noqa: E402
from vision.paper import PaperCalib, paper_corner_mm        # noqa: E402
from vision.targeting import Mount, PaperTargeter           # noqa: E402
from vision.trajectory import circle_plan, sine_plan, target_points, dwell_markers  # noqa: E402
import importlib.util                                       # noqa: E402

spec = importlib.util.spec_from_file_location("tp", os.path.join(ROOT, "scripts", "test_paper.py"))
_tp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(_tp)


def make_calib(cfg, corners_px=None):
    """用合成靶纸造一个标定结果（等价于现场检测成功那一刻）。"""
    paper, pc = _tp.make_paper(cfg.paper)
    scene, truth = _tp.perspective_wrap(paper, pc)
    if corners_px is None:
        from vision.paper import detect_paper
        calib, info = detect_paper(scene, cfg.paper)
        if calib is None:
            raise SystemExit("合成靶纸都没检测到：" + info.get("reason", ""))
        return calib, scene
    mm = paper_corner_mm(cfg.paper)
    H = _perspective(mm, corners_px)
    Hinv = np.linalg.inv(H)
    return PaperCalib(np.asarray(corners_px, np.float64), H, Hinv, 0.0, {}), scene


def _perspective(src, dst):
    import cv2
    return cv2.getPerspectiveTransform(np.asarray(src, np.float32), np.asarray(dst, np.float32))


def quantize(v: float, step: float = 0.01) -> float:
    """模拟协议里 0.01° 的截断。"""
    return round(v / step) * step


def main() -> int:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    calib, _ = make_calib(cfg)
    mount = Mount.from_fov(1280, 720, cfg.control.hfov_deg)
    tg = PaperTargeter(calib, mount)
    tg.set_paper_cfg(cfg.paper)
    print("相机: fx=%.0f fy=%.0f 主点(%.0f,%.0f)" % (mount.fx, mount.fy, mount.cx, mount.cy))
    print("纸角(内角) mm:", np.round(np.asarray(calib.to_paper(*c) for c in []).tolist(), 1)
          if False else np.round(paper_corner_mm(cfg.paper), 1).tolist())

    # ---------- A 自洽性 ----------
    pts = [(0, 0), (60, 90), (-80, 120), (90, -130), (-90, -30)]
    err_a = []
    for x, y in pts:
        yaw, pit = tg.paper_to_angle(x, y)
        bx, by = tg.angle_to_paper(quantize(yaw), quantize(pit))
        err_a.append(math.hypot(bx - x, by - y))
    print("\n[A] 往返误差 mm（0.01° 量化）:", np.round(err_a, 3))
    a_ok = max(err_a) < 1.0

    # ---------- B 角点噪声灵敏度 ----------
    rng = np.random.default_rng(0)
    base = calib.corners
    errs = []
    for trial in range(30):
        noisy = base + rng.normal(0, 1.5, base.shape)
        c2, _ = make_calib(cfg, noisy)          # 视觉"以为"的标定（带检测噪声）
        tg2 = PaperTargeter(c2, mount)
        for x, y in pts:
            yaw, pit = tg2.paper_to_angle(x, y)     # 按错误标定算出的指令角
            ix, iy = tg.angle_to_paper(quantize(yaw), quantize(pit))  # 用真标定算实际落点
            errs.append(math.hypot(ix - x, iy - y))
    print("[B] 角点 ±1.5px 时落点误差: 中位 %.2f mm, p95 %.2f mm"
          % (np.median(errs), np.percentile(errs, 95)))
    b_ok = np.percentile(errs, 95) < 5.0

    # ---------- C 云台滞后 ----------
    def lag_error(plan, tau=0.03, dt=1 / 200, lead_s=0.0):
        """云台一阶跟随；lead_s 为指令提前量（用后面的点算角度）。"""
        wps = plan.waypoints
        yaw, pit = tg.paper_to_angle(wps[0].x, wps[0].y)
        worst = 0.0
        for i, w in enumerate(wps):
            j = min(len(wps) - 1, i + max(1, int(lead_s / dt)))
            ty, tp = tg.paper_to_angle(wps[j].x, wps[j].y)
            yaw += (ty - yaw) * dt / (tau + dt)
            pit += (tp - pit) * dt / (tau + dt)
            ix, iy = tg.angle_to_paper(yaw, pit)
            worst = max(worst, math.hypot(ix - w.x, iy - w.y))
        return worst

    sine = sine_plan(30.0, 1.0, cycles=2, rate_hz=200)
    circ = circle_plan(80.0, period_s=8.0, rate_hz=200)
    lag_sin = lag_error(sine)
    lag_circ = lag_error(circ)
    lag_sin_lead = lag_error(sine, lead_s=0.03)
    print("\n[C] τ=30ms 跟随时最大偏差: 正弦 %.2f mm, 圆 %.2f mm" % (lag_sin, lag_circ))
    print("    正弦加 30ms 提前量后: %.2f mm" % lag_sin_lead)
    print("    正弦(A=30,T=1s) 速度峰值 %.0f mm/s，要求跟随带宽远大于 1Hz"
          % (30 * 2 * math.pi / 1.0))
    c_ok = lag_sin_lead < 5.0 and lag_circ < 5.0

    # ---------- D 打靶时序 ----------
    corners = paper_corner_mm(cfg.paper)
    plan = target_points(corners, dwell_s=0.25, travel_s=0.35, inset_mm=3.0)
    holds = dwell_markers(plan, 0.2)
    print("\n[D] 四点打靶: 总时长 %.2f s，停留区 %d 段，最短停留 %.2f s"
          % (plan.duration, len(holds), min([b - a for a, b in holds], default=0)))
    d_ok = plan.duration < 5.0 and len(holds) == 4 and min(b - a for a, b in holds) >= 0.2

    print("\n结论:", "全部通过" if all([a_ok, b_ok, c_ok, d_ok]) else
          "A=%s B=%s C=%s D=%s" % (a_ok, b_ok, c_ok, d_ok))
    return 0 if all([a_ok, b_ok, c_ok, d_ok]) else 1


if __name__ == "__main__":
    sys.exit(main())