"""颜色阈值标定：对着真实物料采一块区域，自动给出 HSV / LAB 阈值。

    python scripts/calibrate_color.py --camera --color RED
    python scripts/calibrate_color.py --image out/snap.jpg --roi 600,300,120,120 --color RED

现场流程（重要）：
1. 把物料放在比赛时的光照和高度上（不要拿回宿舍调）；
2. 采 5~8 次，覆盖物料的不同朝向；
3. 用几次结果的交集作为最终阈值，宁窄勿宽；
4. 锁死摄像头曝光和白平衡后再标定，否则一切都是白干。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config, open_camera, read_frame  # noqa: E402


def _grab(args) -> np.ndarray:
    if args.image:
        img = cv2.imread(args.image)
        if img is None:
            raise SystemExit("读不到图片：%s" % args.image)
        return img
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    cap = open_camera(cfg)
    for _ in range(10):
        read_frame(cap)
    ok, frame = read_frame(cap)
    cap.release()
    if not ok:
        raise SystemExit("摄像头取帧失败")
    return frame


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=None)
    ap.add_argument("--camera", action="store_true")
    ap.add_argument("--roi", default=None, help="x,y,w,h；不给则弹窗框选")
    ap.add_argument("--color", default="RED")
    ap.add_argument("--margin", type=int, default=18, help="阈值外扩百分比")
    ap.add_argument("--write", default=None, help="写回哪个配置文件")
    args = ap.parse_args()

    img = _grab(args)
    if args.roi:
        x, y, w, h = [int(v) for v in args.roi.split(",")]
    else:
        r = cv2.selectROI("select target, then ENTER", img, showCrosshair=True)
        cv2.destroyWindow("select target, then ENTER")
        x, y, w, h = [int(v) for v in r]
    if w <= 2 or h <= 2:
        raise SystemExit("没有选中区域")
    patch = img[y:y + h, x:x + w]

    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)

    def band(ch, lo_pct=3, hi_pct=97):
        v = ch.reshape(-1).astype(np.float32)
        lo, hi = np.percentile(v, lo_pct), np.percentile(v, hi_pct)
        pad = (hi - lo) * args.margin / 100.0
        return int(max(0, lo - pad)), int(min(255, hi + pad))

    h_lo, h_hi = band(hsv[:, :, 0], 15, 85)
    s_lo, s_hi = band(hsv[:, :, 1])
    v_lo, v_hi = band(hsv[:, :, 2])
    l_lo, l_hi = band(lab[:, :, 0])
    a_lo, a_hi = band(lab[:, :, 1])
    b_lo, b_hi = band(lab[:, :, 2])

    hsv_range = [h_lo, s_lo, v_lo, h_hi, s_hi, v_hi]
    lab_range = [l_lo, a_lo, b_lo, l_hi, a_hi, b_hi]
    report = {
        "color": args.color,
        "roi": [x, y, w, h],
        "hsv": hsv_range,
        "lab": lab_range,
        "median_hsv": [int(v) for v in np.median(hsv.reshape(-1, 3), axis=0)],
        "median_lab": [int(v) for v in np.median(lab.reshape(-1, 3), axis=0)],
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\n提示：红色色相在 0/180 两侧，若 H 区间跨过 0，需要拆成两段，例如")
    print("  [0, %d, %d, %d, 255, 255], [%d, %d, %d, 179, 255, 255]"
          % (s_lo, v_lo, h_hi, 180 - h_lo, s_lo, v_lo))

    if args.write:
        cfg = Config.load(args.write)
        if args.color.upper() == "RED" and h_lo < 10:
            cfg.color.ranges_hsv["RED"] = [
                [0, s_lo, v_lo, max(h_hi, 8), 255, 255],
                [min(170, 180 - h_lo), s_lo, v_lo, 179, 255, 255],
            ]
        else:
            cfg.color.ranges_hsv[args.color.upper()] = [hsv_range]
        cfg.color.ranges_lab[args.color.upper()] = [lab_range]
        cfg.save(args.write)
        print("已写入", args.write)

    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    cv2.imwrite(os.path.join(ROOT, "out", "calib_patch_%s.png" % args.color), patch)
    return 0


if __name__ == "__main__":
    sys.exit(main())