"""靶纸检出诊断：为什么没检出 / 四个角点抖不抖。

两种用法：

    # 1) 抓一帧，打印完整检测诊断（阈值、对比度、占比、失败原因）
    ./run.sh scripts/diagnose_paper.py

    # 2) 连拍 N 帧，量四个角点的抖动（判断"轻微跳动"是否正常）
    ./run.sh scripts/diagnose_paper.py --frames 60

抖动要看的不是"看起来稳不稳"，而是三个数：
    σ        —— 随机噪声，正常情况下 0.5 px 以内
    峰峰值   —— 偶尔跳一下有多大，超过 2 px 说明有周期性干扰
    相邻帧跳变 —— 这才是标定锁定判据用的量（wait_paper 里默认阈值 2 px）

换算成毫米才有意义：1.5 m 外 A4 内框只有 77 px 宽，
1 px ≈ 2.45 mm，而打靶判定线是 10 mm。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vision import Config                                   # noqa: E402
from vision.paper import detect_paper, draw_paper_debug   # noqa: E402
from vision.pipeline import apply_flip, open_camera, read_frame  # noqa: E402

OUT = os.path.join(ROOT, "out")


def grab(cap, cfg, warm: int):
    """丢掉前 warm 帧（等曝光稳定），返回一帧已经翻转好的图。"""
    frame = None
    for _ in range(max(1, warm)):
        ok, f = read_frame(cap)
        if ok and f is not None:
            frame = f
    if frame is None:
        return None
    return apply_flip(frame, cfg.camera.flip)


def print_single(frame, cfg) -> int:
    calib, info = detect_paper(frame, cfg.paper)
    print("检出:", calib is not None)
    print("图像:", frame.shape[1], "x", frame.shape[0])
    print("阈值:", json.dumps({
        "dark_thresh": cfg.paper.dark_thresh,
        "min_contrast": cfg.paper.min_contrast,
        "paper_min_brightness": cfg.paper.paper_min_brightness,
        "min_area_ratio": cfg.paper.min_area_ratio,
        "aspect_tol": cfg.paper.aspect_tol,
        "close_kernel": cfg.paper.close_kernel,
    }, ensure_ascii=False))
    print("诊断:", json.dumps({k: v for k, v in info.items() if k != "quad"},
                             ensure_ascii=False, indent=1))
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    print("灰度: 平均 %.1f  最小 %d  最大 %d  暗像素(<%d)占比 %.1f%%"
          % (gray.mean(), gray.min(), gray.max(), cfg.paper.dark_thresh,
             100.0 * (gray < cfg.paper.dark_thresh).mean()))
    if calib is not None:
        print("四角(图像 px):", np.round(calib.corners, 1).tolist())
        print("重投影: %.2f mm" % calib.reproj_err_mm)
    return 0 if calib is not None else 1


def print_jitter(caps, cfg, frames: int) -> int:
    corners = []
    missed = 0
    t0 = time.perf_counter()
    for i in range(frames):
        frame = grab(caps, cfg, warm=1)
        if frame is None:
            missed += 1
            continue
        calib, _ = detect_paper(frame, cfg.paper)
        if calib is None:
            missed += 1
            continue
        corners.append(np.asarray(calib.corners, dtype=np.float64))
    elapsed = time.perf_counter() - t0

    got = len(corners)
    print("连拍 %d 帧：检出 %d 帧，漏检 %d 帧，用时 %.2f s → %.1f fps（含检测）"
          % (frames, got, missed, elapsed, frames / max(elapsed, 1e-6)))
    if got < 2:
        print("少于 2 帧，量不出抖动")
        return 1 if missed else 0

    a = np.stack(corners)                       # (n, 4, 2)
    mean = a.mean(axis=0)
    std = a.std(axis=0)                         # 每个角点每个轴
    span = a.max(axis=0) - a.min(axis=0)        # 峰峰值
    jump = np.abs(np.diff(a, axis=0)).max(axis=(1, 2))   # 相邻帧最大跳变

    # 像素 → 毫米：用内框宽（190 mm）反算
    w_px = float(np.linalg.norm(np.mean(a[:, 1] - a[:, 0], axis=0)))
    mm_per_px = 190.0 / max(w_px, 1e-6)
    print("纸内框宽 %.1f px → 1 px ≈ %.2f mm" % (w_px, mm_per_px))
    print()
    print("角点    平均位置            σ(px)      峰峰(px)   换算(mm)")
    for i in range(4):
        s = float(np.hypot(std[i, 0], std[i, 1]))
        p = float(np.hypot(span[i, 0], span[i, 1]))
        print("  P%d  (%7.1f, %7.1f)   %.2f      %.2f      %.2f"
              % (i + 1, mean[i, 0], mean[i, 1], s, p, p * mm_per_px))
    print()
    print("相邻帧最大跳变 %.2f px (%.2f mm)，中位 %.2f px"
          % (jump.max(), jump.max() * mm_per_px, float(np.median(jump))))

    ok_sigma = float(np.hypot(std[:, 0], std[:, 1]).max()) <= 1.0
    ok_jump = float(jump.max()) <= 2.0
    print("判定: σ %s；帧间跳变 %s（标定锁定阈值 2 px）"
          % ("正常" if ok_sigma else "偏大", "正常" if ok_jump else "偏大"))
    if not ok_jump:
        print("  → 检查：曝光是否锁死(P=0.01 曝光在自动调整)、灯光频闪(50Hz)、"
              "摄像头支架是否在晃")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=1,
                    help=">1 时连拍这么多帧，量四点抖动")
    ap.add_argument("--warm", type=int, default=25, help="丢弃前多少帧")
    ap.add_argument("--index", type=int, default=None, help="摄像头编号，默认用配置")
    ap.add_argument("--save", default="", help="存一张带标注的调试图")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    args = ap.parse_args()

    cfg = Config.load(args.config)
    if args.index is not None:
        cfg.camera.index = args.index

    cap = open_camera(cfg)
    if not cap.isOpened():
        print("摄像头打不开：index=%d" % cfg.camera.index)
        return 1
    print("摄像头 index=%d  %dx%d" % (cfg.camera.index, cfg.camera.width, cfg.camera.height))

    try:
        if args.frames > 1:
            return print_jitter(cap, cfg, args.frames)

        frame = grab(cap, cfg, args.warm)
        if frame is None:
            print("抓帧失败")
            return 1
        if args.save:
            cv2.imwrite(args.save, frame)
            print("原图:", args.save)
        rc = print_single(frame, cfg)
        if args.save:
            calib, info = detect_paper(frame, cfg.paper)
            dbg = os.path.splitext(args.save)[0] + "_debug.jpg"
            cv2.imwrite(dbg, draw_paper_debug(frame, calib, info, cfg.paper))
            print("标注图:", dbg)
        return rc
    finally:
        cap.release()


if __name__ == "__main__":
    sys.exit(main())