"""标定工具：相机内参 / 激光同轴偏差 / 纸面网格补偿。

    run.cmd scripts\\calibrate.py intrinsics --images calib/chess --cols 9 --rows 6 --square 25
    run.cmd scripts\\calibrate.py laser
    run.cmd scripts\\calibrate.py grid --csv calib/grid.csv
    run.cmd scripts\\calibrate.py grid --demo
    run.cmd scripts\\calibrate.py check

产物统一写到 config/calib.json，视觉主程序启动时读一次即可。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config, open_camera, read_frame                     # noqa: E402
from vision.calib import CalibFile, LaserOffset, calibrate_camera       # noqa: E402
from vision.laser import detect_spot, draw_spot, spot_in_paper          # noqa: E402
from vision.paper import detect_paper, draw_paper_debug                 # noqa: E402
from vision.targeting import Mount                                      # noqa: E402

CALIB_PATH = os.path.join(ROOT, "config", "calib.json")


def cmd_intrinsics(args) -> int:
    files = []
    for ext in ("*.jpg", "*.jpeg", "*.png", "*.bmp"):
        files += glob.glob(os.path.join(args.images, ext))
    files.sort()
    if not files:
        print("没找到图片：", args.images)
        return 1
    imgs = []
    for f in files:
        im = cv2.imread(f)
        if im is not None:
            imgs.append(im)
    print("读入 %d 张，开始找棋盘格（内角点 %dx%d）..." % (len(imgs), args.cols, args.rows))
    try:
        cam = calibrate_camera(imgs, args.cols, args.rows, args.square)
    except ValueError as e:
        print("标定失败：", e)
        return 1
    print("重投影 RMS = %.3f px（< 0.5 算好，> 1.0 说明图拍得不行）" % cam.rms)
    print("fx=%.1f fy=%.1f cx=%.1f cy=%.1f" % (cam.mtx[0, 0], cam.mtx[1, 1],
                                               cam.mtx[0, 2], cam.mtx[1, 2]))
    print("畸变 k1=%.4f k2=%.4f p1=%.4f p2=%.4f k3=%.4f" % tuple(cam.dist.ravel()[:5]))
    cf = CalibFile.load(CALIB_PATH)
    cf.camera = cam
    cf.save(CALIB_PATH)
    print("已写入", os.path.relpath(CALIB_PATH, ROOT))
    return 0


def cmd_laser(args) -> int:
    """让激光打在纸中心，读出它相对相机光轴的固定偏差。"""
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    cf = CalibFile.load(CALIB_PATH)
    cap = open_camera(cfg)
    if not cap.isOpened():
        print("摄像头打不开")
        return 1
    m = Mount.from_fov(cfg.camera.width, cfg.camera.height, cfg.control.hfov_deg)
    print("操作：转云台让【激光光斑】落在纸中心十字上，画面里能看到绿色圈就是识别到了。")
    print("      按 s 保存，q 退出。")
    saved = None
    try:
        while True:
            ok, frame = read_frame(cap)
            if not ok:
                continue
            if cf.camera.size != (0, 0):
                frame = cf.camera.undistort(frame)
            calib, info = detect_paper(frame, cfg.paper)
            vis = draw_paper_debug(frame, calib, info, cfg.paper) if calib else frame.copy()
            roi = None
            mean_y = 0.0
            if calib is not None:
                roi = np.zeros(frame.shape[:2], np.uint8)
                cv2.fillPoly(roi, [calib.polygon()], 255)
                mean_y = float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)[roi > 0].mean())
            sp = detect_spot(frame, roi)
            vis = draw_spot(vis, sp, "paper:%s  mean=%.0f" % (info.get("reason", "-"), mean_y))
            cv2.drawMarker(vis, (int(m.cx), int(m.cy)), (0, 255, 255),
                           cv2.MARKER_CROSS, 30, 1)
            if sp is not None and calib is not None:
                dyaw = np.degrees(np.arctan2(sp.u - m.cx, m.fx))
                dpitch = np.degrees(np.arctan2(sp.v - m.cy, m.fy))
                cv2.putText(vis, "dyaw=%+.3f deg  dpitch=%+.3f deg" % (dyaw, dpitch),
                            (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
            if not args.no_show:
                cv2.imshow("calib_laser", vis)
                k = cv2.waitKey(1) & 0xFF
                if k in (27, ord("q")):
                    break
                if k == ord("s") and sp is not None:
                    dyaw = float(np.degrees(np.arctan2(sp.u - m.cx, m.fx)))
                    dpitch = float(np.degrees(np.arctan2(sp.v - m.cy, m.fy)))
                    saved = LaserOffset(dyaw, dpitch,
                                        float(np.hypot(sp.u - m.cx, sp.v - m.cy)))
                    cf.laser = saved
                    cf.save(CALIB_PATH)
                    print("已保存: dyaw=%+.3f° dpitch=%+.3f°（像素偏差 %.1f）"
                          % (dyaw, dpitch, saved.residual_px))
    finally:
        cap.release()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass
    return 0 if saved is not None else 2


def cmd_grid(args) -> int:
    cf = CalibFile.load(CALIB_PATH)
    if args.demo:
        rng = np.random.default_rng(1)
        xs = np.linspace(-80, 80, 9)
        ys = np.linspace(-120, 120, 11)
        X, Y = np.meshgrid(xs, ys)
        x, y = X.ravel(), Y.ravel()
        # 人为造一个系统误差：比例 + 旋转 + 三次项
        dx = 0.012 * x + 0.004 * y + 2e-6 * x ** 3
        dy = -0.009 * y + 0.003 * x + 1.5e-6 * y ** 3
        rms = cf.grid.fit(x, y, dx, dy)
        # 补偿后：下达点是 (目标-预测误差)，实际落点 = 下达点 + 真误差
        pred = cf.grid._design(x, y) @ np.stack([cf.grid.cx, cf.grid.cy], axis=1)
        before = float(np.sqrt(np.mean(dx ** 2 + dy ** 2)))
        after = float(np.sqrt(np.mean((dx - pred[:, 0]) ** 2 + (dy - pred[:, 1]) ** 2)))
        print("[demo] 人为误差 RMS %.2f mm → 补偿后 %.2f mm（降 %.0f%%），拟合 RMS %.3f"
              % (before, after, 100 * (1 - after / max(before, 1e-9)), rms))
        if args.save:
            cf.save(CALIB_PATH)          # 演示数据绝不能写进现场标定
            print("（演示系数已写入，仅用于验证流程）")
        else:
            print("（演示数据未写盘；确认流程没问题后，用真实 CSV 生成）")
        return 0

    if not args.csv:
        print("需要 --csv（列：x_target,y_target,x_meas,y_meas，单位 mm）或 --demo")
        return 1
    data = np.genfromtxt(args.csv, delimiter=",", names=True)
    need = {"x_target", "y_target", "x_meas", "y_meas"}
    if not need.issubset(set(data.dtype.names or ())):
        print("CSV 列名需要：", sorted(need))
        return 1
    dx = data["x_meas"] - data["x_target"]
    dy = data["y_meas"] - data["y_target"]
    cf.grid = type(cf.grid)(order=args.order, scale_mm=args.scale)
    rms = cf.grid.fit(data["x_target"], data["y_target"], dx, dy)
    before = float(np.sqrt(np.mean(dx ** 2 + dy ** 2)))
    print("样本 %d 个，拟合 RMS %.3f mm，补偿前 RMS %.2f mm" % (len(dx), rms, before))
    cf.save(CALIB_PATH)
    print("已写入", os.path.relpath(CALIB_PATH, ROOT))
    return 0


def cmd_check(args) -> int:
    cf = CalibFile.load(CALIB_PATH)
    print("标定文件:", os.path.relpath(CALIB_PATH, ROOT),
          "(存在)" if os.path.exists(CALIB_PATH) else "(不存在，全是默认值)")
    c = cf.camera
    print("相机内参:", "未标定" if c.size == (0, 0) else
          "fx=%.1f fy=%.1f rms=%.3f" % (c.mtx[0, 0], c.mtx[1, 1], c.rms))
    print("激光偏差: dyaw=%+.3f° dpitch=%+.3f°" % (cf.laser.dyaw_deg, cf.laser.dpitch_deg))
    print("网格补偿:", "未标定" if not cf.grid.ready else
          "order=%d 系数 %d 项" % (cf.grid.order, len(cf.grid.cx)))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("intrinsics", help="棋盘格内参标定")
    p.add_argument("--images", required=True)
    p.add_argument("--cols", type=int, default=9, help="内角点数（横向）")
    p.add_argument("--rows", type=int, default=6)
    p.add_argument("--square", type=float, default=25.0, help="格子边长 mm")
    p.set_defaults(func=cmd_intrinsics)

    p = sub.add_parser("laser", help="激光同轴偏差")
    p.add_argument("--no-show", action="store_true")
    p.set_defaults(func=cmd_laser)

    p = sub.add_parser("grid", help="网格补偿")
    p.add_argument("--csv", default=None)
    p.add_argument("--demo", action="store_true")
    p.add_argument("--order", type=int, default=2)
    p.add_argument("--scale", type=float, default=100.0)
    p.add_argument("--save", action="store_true", help="demo 时也写盘（一般不用）")
    p.set_defaults(func=cmd_grid)

    p = sub.add_parser("check", help="查看当前标定")
    p.set_defaults(func=cmd_check)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())