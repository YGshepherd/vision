"""用已知距离的 A4 靶纸反推相机视场角（现场必做一次）。

    # 把纸放平、正对镜头，量出镜头到纸面的距离
    ./run.sh scripts/measure_fov.py --dist 1500
    ./run.sh scripts/measure_fov.py --dist 1500 --save     # 直接写进配置

为什么必须实测：
    control.hfov_deg 是纸面坐标 → 云台角度的换算基准。
    写成 62° 而实际 88°，边缘处的角度会差 40%，打靶整体偏出去，
    而且越靠边偏得越多——这种系统误差靠调 PID 是补不回来的。

原理：
    fx = 距离 × 内框像素宽 / 内框实际宽(190 mm)
    hfov = 2·atan(图宽 / (2·fx))
    fy 和 vfov 用高度那条边同样算，两个 fx 应接近（差太多说明纸没摆正）。
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config                                   # noqa: E402
from vision.paper import detect_paper                       # noqa: E402
from vision.pipeline import apply_flip, open_camera, read_frame  # noqa: E402


def quad_sizes(quad):
    """四边形对边平均长度（抗透视）：返回 (宽 px, 高 px)。"""
    d = lambda a, b: float(np.linalg.norm(quad[a] - quad[b]))
    return 0.5 * (d(0, 1) + d(3, 2)), 0.5 * (d(1, 2) + d(0, 3))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", type=float, default=1500.0,
                    help="镜头到纸面的距离，单位 mm（自己量准，1 cm 误差=0.7%% 角度误差）")
    ap.add_argument("--frames", type=int, default=40, help="取多少帧求中位数")
    ap.add_argument("--save", action="store_true", help="把算出的 hfov 写进配置")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    args = ap.parse_args()

    cfg = Config.load(args.config)
    cap = open_camera(cfg)
    if not cap.isOpened():
        print("打不开摄像头")
        return 1

    ws, hs = [], []
    try:
        for _ in range(args.frames):
            ok, frame = read_frame(cap)
            if not ok or frame is None:
                continue
            frame = apply_flip(frame, cfg.camera.flip)
            calib, info = detect_paper(frame, cfg.paper)
            if calib is None:
                continue
            w, h = quad_sizes(calib.corners)
            ws.append(w)
            hs.append(h)
    finally:
        cap.release()

    if len(ws) < 5:
        print("只检出 %d 帧，太少。确认纸在画面里、光照够、距离不要太远。" % len(ws))
        return 1

    w_px = float(np.median(ws))
    h_px = float(np.median(hs))
    W = cfg.camera.width
    H = cfg.camera.height
    inner_w = cfg.paper.paper_w_mm - 2 * cfg.paper.border_mm
    inner_h = cfg.paper.paper_h_mm - 2 * cfg.paper.border_mm

    fx = args.dist * w_px / inner_w
    fy = args.dist * h_px / inner_h
    hfov = 2 * math.degrees(math.atan(W / (2 * fx)))
    vfov = 2 * math.degrees(math.atan(H / (2 * fy)))

    print("采样 %d 帧，中位数：" % len(ws))
    print("  内框像素  %.1f × %.1f px" % (w_px, h_px))
    print("  焦距      fx=%.1f  fy=%.1f  （两者相差 %.1f%%，>5%% 说明纸没正对镜头）"
          % (fx, fy, 100 * abs(fx - fy) / max(fx, fy, 1)))
    print("  视场角    水平 %.1f°   垂直 %.1f°" % (hfov, vfov))
    print("  旧配置    %.1f°" % cfg.control.hfov_deg)

    if hfov > 70:
        print("  ⚠ 广角镜头（>70°）：画面边缘畸变明显，强烈建议先做内参标定")
        print("     ./run.sh scripts/calibrate.py intrinsics --images calib/chess")

    if args.save:
        from vision.config import Config as _C
        new = _C.load(args.config)
        new.control.hfov_deg = round(hfov, 1)
        new.save(args.config)
        print("已写入 %s：control.hfov_deg = %.1f" % (os.path.relpath(args.config, ROOT), hfov))
    else:
        run = "./run.sh" if sys.platform.startswith("linux") else "run.cmd"
        print("写入配置：%s scripts/measure_fov.py --dist %.0f --save" % (run, args.dist))
    return 0


if __name__ == "__main__":
    sys.exit(main())