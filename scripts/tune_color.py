"""颜色阈值实时调参器（用笔记本摄像头也能调）。

    python scripts/tune_color.py --index 0
    python scripts/tune_color.py --index 0 --color GREEN
    python scripts/tune_color.py --dry-run --image out/live_raw.jpg   # 不开窗口，出预览图

窗口里的滑块：
    H1lo / H1hi   第一段色相区间（红色用 0~7）
    H2lo / H2hi   第二段色相区间（红色用 173~179；其它颜色把它设成 0 / 0 即关闭）
    Smin / Vmin   饱和度、亮度下限
    Vmax          亮度上限——**调黑色必须用它**（黑色 = V 小，把上限压到 60~80）
    Kernel        形态学核大小（奇数）

按键：s 保存到 config、r 恢复默认、q 退出。
调好的标志：目标区域是白块，皮肤/桌面/背景全黑。
"""
from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config                     # noqa: E402
from vision.color import masks_for            # noqa: E402

WIN = "tune_color"



def _backend(cfg=None):
    """按平台选后端（Linux 上没有 DirectShow）"""
    try:
        from vision.pipeline import camera_backend
        return camera_backend(cfg.camera if cfg is not None else None)
    except Exception:
        return cv2.CAP_ANY


def build_mask(frame: np.ndarray, color: str, p: dict) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    ranges = []
    vmax = p.get("vmax", 255)
    if p["h1hi"] >= p["h1lo"]:
        ranges.append((p["h1lo"], p["smin"], p["vmin"], p["h1hi"], 255, vmax))
    if p["h2hi"] >= p["h2lo"] and p["h2hi"] > 0 and p["h2lo"] > 0:
        ranges.append((p["h2lo"], p["smin"], p["vmin"], p["h2hi"], 255, vmax))
    mask = masks_for(hsv, ranges) if ranges else np.zeros(hsv.shape[:2], np.uint8)
    k = max(1, p["kernel"])
    k = k if k % 2 == 1 else k + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def render(frame: np.ndarray, mask: np.ndarray) -> np.ndarray:
    vis = frame.copy()
    overlay = vis.copy()
    overlay[mask > 0] = (0, 255, 0)
    vis = cv2.addWeighted(overlay, 0.45, vis, 0.55, 0)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        area = cv2.contourArea(c)
        if area < 200:
            continue
        x, y, w, h = cv2.boundingRect(c)
        cv2.rectangle(vis, (x, y), (x + w, y + h), (0, 255, 255), 2)
        cv2.putText(vis, "area %d" % int(area), (x, max(16, y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
    return vis


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=None, help="默认取配置里的 camera.index")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    ap.add_argument("--color", default=None, help="默认取配置里的 preferred_color，再不行用 RED")
    ap.add_argument("--image", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--frames", type=int, default=0, help="跑 N 帧后自动退出（冒烟测试用）")
    ap.add_argument("--save-to", default=None, help="保存到哪个配置文件，默认同 --config")
    args = ap.parse_args()

    cfg = Config.load(args.config)
    if args.index is None:
        args.index = cfg.camera.index
    color = (args.color or cfg.stability.preferred_color or "RED").upper()
    if color not in cfg.color.ranges_hsv:
        print("配置里没有颜色 %s，可选：%s" % (color, ", ".join(cfg.color.ranges_hsv)))
        return 1
    rngs = cfg.color.ranges_hsv.get(color, [(0, 140, 70, 10, 255, 255)])
    r1 = rngs[0]
    r2 = rngs[1] if len(rngs) > 1 else (0, 0, 0, 0, 0, 0)
    p = dict(h1lo=r1[0], smin=r1[1], vmin=r1[2], h1hi=r1[3],
             h2lo=r2[0], h2hi=r2[3], vmax=r1[5], kernel=3)
    print("调色对象：%s（摄像头 index=%d）" % (color, args.index))

    if args.dry_run or args.image:
        img = cv2.imread(args.image) if args.image else None
        if img is None:
            cap = cv2.VideoCapture(args.index, _backend(cfg))
            for _ in range(8):
                cap.read()
            ok, img = cap.read()
            cap.release()
            if not ok:
                print("取帧失败")
                return 1
        mask = build_mask(img, color, p)
        out = render(img, mask)
        path = os.path.join(ROOT, "out", "tune_preview.jpg")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cv2.imwrite(path, out)
        print("预览已保存：%s（%d 个候选，参数 %s）" % (path, int(mask.sum() / 255), p))
        return 0

    cap = cv2.VideoCapture(args.index, _backend(cfg))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.camera.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.camera.height)
    if not cap.isOpened():
        print("摄像头打不开，先用 scripts\\check_camera.py 找编号")
        return 1

    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WIN, 960, 540)
    cv2.createTrackbar("H1lo", WIN, p["h1lo"], 179, lambda v: None)
    cv2.createTrackbar("H1hi", WIN, p["h1hi"], 179, lambda v: None)
    cv2.createTrackbar("H2lo", WIN, p["h2lo"], 179, lambda v: None)
    cv2.createTrackbar("H2hi", WIN, p["h2hi"], 179, lambda v: None)
    cv2.createTrackbar("Smin", WIN, p["smin"], 255, lambda v: None)
    cv2.createTrackbar("Vmin", WIN, p["vmin"], 255, lambda v: None)
    cv2.createTrackbar("Vmax", WIN, p["vmax"], 255, lambda v: None)
    cv2.createTrackbar("Kernel", WIN, 3, 15, lambda v: None)

    print("按 s 保存，r 恢复默认，q 退出。")
    shown = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                continue
            shown += 1
            p["h1lo"] = cv2.getTrackbarPos("H1lo", WIN)
            p["h1hi"] = cv2.getTrackbarPos("H1hi", WIN)
            p["h2lo"] = cv2.getTrackbarPos("H2lo", WIN)
            p["h2hi"] = cv2.getTrackbarPos("H2hi", WIN)
            p["smin"] = cv2.getTrackbarPos("Smin", WIN)
            p["vmin"] = cv2.getTrackbarPos("Vmin", WIN)
            p["vmax"] = cv2.getTrackbarPos("Vmax", WIN)
            p["kernel"] = max(1, cv2.getTrackbarPos("Kernel", WIN))
            mask = build_mask(frame, color, p)
            cv2.imshow(WIN, render(frame, mask))
            key = cv2.waitKey(1) & 0xFF
            if args.frames and shown >= args.frames:
                break
            if key in (27, ord("q")):
                break
            if key == ord("s"):
                new_ranges = [[p["h1lo"], p["smin"], p["vmin"], p["h1hi"], 255, p["vmax"]]]
                if p["h2hi"] > 0 and p["h2lo"] > 0 and p["h2hi"] >= p["h2lo"]:
                    new_ranges.append([p["h2lo"], p["smin"], p["vmin"],
                                       p["h2hi"], 255, p["vmax"]])
                cfg.color.ranges_hsv[color] = new_ranges
                cfg.color.morph_kernel = p["kernel"]
                dst = args.save_to or args.config
                cfg.save(dst)
                print("已保存到 %s：%s" % (dst, new_ranges))
            if key == ord("r"):
                defaults = dict(H1lo=0, H1hi=10, H2lo=170, H2hi=179,
                                Smin=120, Vmin=70, Vmax=255, Kernel=3)
                for name, val in defaults.items():
                    cv2.setTrackbarPos(name, WIN, val)
    finally:
        cap.release()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())