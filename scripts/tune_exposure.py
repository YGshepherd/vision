"""锁曝光：画面过曝时 HSV 阈值全失效，这一步比调颜色阈值更优先。

    run.cmd scripts\\tune_exposure.py --index 0                    # 扫描一遍，推荐一个值
    run.cmd scripts\\tune_exposure.py --index 0 --apply -6         # 锁定该值并实时预览
    run.cmd scripts\\tune_exposure.py --index 0 --apply -6 --save  # 连同写入 config/default.json
    run.cmd scripts\\tune_exposure.py --index 0 --live             # 滑条手调（最直观）

为什么要手动曝光：
  自动曝光每帧都在根据画面重新算亮度，白纸一进画面它就把整幅压暗，
  彩色小灯的 HSV 阈值跟着漂，目标一会判得出一会判不出。
  比赛现场光照固定，锁死曝光+白平衡才是稳定的做法。

Windows(DShow) 的 CAP_PROP_EXPOSURE 是 log2(秒)：-6 ≈ 1/64 s，-5 ≈ 1/32 s。
每换一个值要丢掉几帧，驱动才会真正生效，所以扫描时不能只读一帧。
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

OUT = os.path.join(ROOT, "out")
CFG_PATH = os.path.join(ROOT, "config", "default.json")

TARGET_MEAN = 120.0        # 纸面/目标的理想平均灰度：留够高光余量又不过暗
CLIP_LIMIT = 0.02          # 允许 2% 像素贴到 250 以上（高光反光点）


def silence_opencv() -> None:
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
    except Exception:
        pass
    try:
        cv2.setLogLevel(0)
    except Exception:
        pass


def _backend(name: str) -> int:
    """把 --backend 转成 OpenCV 常量；auto 时沿用项目默认（Windows=DSHOW）。"""
    if name == "msmf":
        return getattr(cv2, "CAP_MSMF", cv2.CAP_ANY)
    if name == "dshow":
        return getattr(cv2, "CAP_DSHOW", cv2.CAP_ANY)
    if name == "any":
        return cv2.CAP_ANY
    from vision.pipeline import camera_backend
    return camera_backend()


def open_cap(index: int, w: int, h: int, fps: int, backend: str = "auto"):
    cap = cv2.VideoCapture(index, _backend(backend))
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    cap.set(cv2.CAP_PROP_FPS, fps)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    return cap


def set_manual(cap, manual: bool) -> None:
    """手动/自动曝光开关。0.25 是 OpenCV 约定的 DShow 手动挡标记。"""
    try:
        if sys.platform.startswith("win"):
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25 if manual else 0.75)
        else:
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1 if manual else 3)
    except Exception:
        pass


def stats(frame) -> tuple[float, float, float]:
    """返回 平均灰度 / 标准差 / 过曝像素占比。"""
    if frame.ndim == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    mean = float(gray.mean())
    std = float(gray.std())
    clip = float((gray >= 250).mean())
    return mean, std, clip


def measure(cap, warm: int = 5, n: int = 5):
    """丢掉前 warm 帧（驱动要几帧才应用新参数），再取 n 帧平均。"""
    last = None
    for _ in range(warm):
        ok, f = cap.read()
        if not ok:
            return None
    acc = []
    for _ in range(n):
        ok, f = cap.read()
        if not ok:
            continue
        last = f
        acc.append(stats(f))
    if not acc:
        return None
    arr = np.array(acc)
    return float(arr[:, 0].mean()), float(arr[:, 1].mean()), float(arr[:, 2].mean()), last


def verdict(mean: float, std: float, clip: float) -> str:
    if clip > 0.25:
        return "严重过曝"
    if mean > 205 and clip > CLIP_LIMIT:
        return "过曝"
    if mean < 45:
        return "过暗"
    if std < 22:
        return "发灰"
    if abs(mean - TARGET_MEAN) <= 30:
        return "合适"
    return "偏亮" if mean > TARGET_MEAN else "偏暗"


def do_sweep(cap, args) -> int:
    values = args.values
    print("扫描曝光值（%d 档，每档丢 %d 帧再测 %d 帧）..." % (len(values), args.warm, args.frames))
    print("-" * 62)
    print("%8s %8s %8s %8s   判定" % ("曝光", "亮度", "对比度", "过曝%"))
    rows = []
    for v in values:
        set_manual(cap, True)
        cap.set(cv2.CAP_PROP_EXPOSURE, float(v))
        got = measure(cap, args.warm, args.frames)
        if got is None:
            print("%8.1f   读取失败" % v)
            continue
        mean, std, clip, frame = got
        print("%8.1f %8.1f %8.1f %7.1f%%   %s" % (v, mean, std, clip * 100, verdict(mean, std, clip)))
        rows.append((v, mean, std, clip, frame))
        if not args.no_save:
            cv2.imwrite(os.path.join(OUT, "expo_%+.0f.jpg" % v), frame)

    print("-" * 62)
    if not rows:
        print("所有档位都读不到图，检查摄像头是否被占用。")
        return 1

    # 判断驱动是否真的理会了手动曝光：亮度几乎不动说明这个摄像头不支持
    means = [r[1] for r in rows]
    if max(means) - min(means) < 8:
        print("注意：亮度几乎不随曝光值变化 —— 这个摄像头（或其驱动）")
        print("      可能不支持手动曝光。对策略：")
        print("      1) 关掉背后的强光（窗户/台灯），靠遮挡改善，别指望参数")
        print("      2) 换一个 UVC 摄像头（多数免驱摄像头支持手动曝光）")
        print("      3) 用 --live 试试拉 Gain，有的驱动把亮度藏在增益里")

    ok_rows = [r for r in rows if r[3] <= CLIP_LIMIT and 50 <= r[1] <= 200]
    if ok_rows:
        best = min(ok_rows, key=lambda r: abs(r[1] - TARGET_MEAN))
        print("推荐曝光值：%.0f（亮度 %.0f，过曝 %.1f%%）" % (best[0], best[1], best[3] * 100))
        print("锁定预览：run.cmd scripts\\tune_exposure.py --index %d --apply %.0f"
              % (args.index, best[0]))
        print("写入配置：run.cmd scripts\\tune_exposure.py --index %d --apply %.0f --save"
              % (args.index, best[0]))
    else:
        print("没有一档既不过曝又不过暗。先改环境（避开窗户/加遮光），再重扫。")
        print("若必须硬扛，选过曝最少的：%.0f" % min(rows, key=lambda r: r[3])[0])
    return 0


def do_preview(cap, args, exposure: float | None):
    """预览：叠加亮度/过曝信息，s 保存配置，q 退出。"""
    if exposure is not None:
        set_manual(cap, True)
        cap.set(cv2.CAP_PROP_EXPOSURE, float(exposure))
    else:
        set_manual(cap, not args.auto)

    win = "tune_exposure (s=保存 q=退出)"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)

    def on_expo(x):
        cap.set(cv2.CAP_PROP_EXPOSURE, float(x) / 10.0)

    def on_gain(x):
        cap.set(cv2.CAP_PROP_GAIN, float(x))

    raw = cap.get(cv2.CAP_PROP_EXPOSURE)
    if exposure is None and raw == raw:      # 非 NaN
        exposure = float(raw)
    cv2.createTrackbar("exposure x10", win, int((exposure or -5.0) * 10), 0, on_expo)
    cv2.createTrackbar("gain", win, int(cap.get(cv2.CAP_PROP_GAIN) or 0), 255, on_gain)

    print("预览中：拖滑条看亮度，s 保存到 config/default.json，q 退出。")
    saved = False
    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        mean, std, clip = stats(frame)
        vis = frame.copy()
        txt = "exp=%.1f  mean=%.0f  std=%.0f  clip=%.1f%%" % (
            cv2.getTrackbarPos("exposure x10", win) / 10.0, mean, std, clip * 100)
        cv2.putText(vis, txt, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3)
        cv2.putText(vis, txt, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0), 1)
        v = verdict(mean, std, clip)
        cv2.putText(vis, v, (8, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (0, 255, 0) if v == "合适" else (0, 0, 255), 2)
        cv2.imshow(win, vis)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or key == 27:
            break
        if key == ord("s"):
            expo = cv2.getTrackbarPos("exposure x10", win) / 10.0
            save_cfg(args, expo, int(cv2.getTrackbarPos("gain", win)))
            saved = True
    cv2.destroyWindow(win)
    if not saved:
        print("未保存。要固化就加 --save，或在预览里按 s。")
    return 0


def save_cfg(args, exposure: float, gain: int | None = None) -> None:
    """只改 camera 段，其余配置原样保留（否则会把颜色阈值等一起清掉）。"""
    path = args.config if os.path.isabs(args.config) else os.path.join(ROOT, args.config)
    data = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    cam = data.get("camera", {})
    cam.update({
        "index": args.index,
        "width": args.width,
        "height": args.height,
        "fps": args.fps,
        "backend": args.backend,
        "lock_exposure": True,
        "exposure": round(float(exposure), 2),
    })
    if args.lock_wb:
        cam["lock_white_balance"] = True
    data["camera"] = cam
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("已写入 %s（曝光 %.1f）" % (os.path.relpath(path, ROOT), exposure))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=None, help="默认取配置文件里的 camera.index")
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--fps", type=int, default=None)
    ap.add_argument("--backend", default=None,
                    choices=["auto", "dshow", "msmf", "any"],
                    help="默认取配置文件；外接 USB 相机在 msmf 下常能跑到 30fps")
    ap.add_argument("--values", default="-10,-9,-8,-7,-6,-5,-4,-3,-2,-1,0",
                    help="扫描的曝光值列表（逗号分隔，log2 秒）")
    ap.add_argument("--warm", type=int, default=5, help="每档丢掉的预热帧")
    ap.add_argument("--frames", type=int, default=5, help="每档测量的帧数")
    ap.add_argument("--apply", type=float, default=None, help="锁定到该曝光值并预览")
    ap.add_argument("--live", action="store_true", help="滑条手调模式")
    ap.add_argument("--auto", action="store_true", help="预览时保持自动曝光")
    ap.add_argument("--save", action="store_true", help="把结果写入配置文件")
    ap.add_argument("--config", default=os.path.join("config", "default.json"),
                    help="保存到哪个配置文件")
    ap.add_argument("--lock-wb", action="store_true", help="同时锁白平衡")
    ap.add_argument("--no-save", action="store_true", help="不保存样张")
    ap.add_argument("--no-show", action="store_true", help="不开窗口（无显示器时用）")
    args = ap.parse_args()

    silence_opencv()
    os.makedirs(OUT, exist_ok=True)
    args.values = [float(v) for v in args.values.split(",") if v.strip()]

    # 没显式指定的参数一律跟随配置文件——否则新手照着 README 敲命令，
    # 会惊讶地发现"明明配了外接相机，怎么打开的是笔记本的那个"。
    from vision.config import Config
    cfg = Config.load(args.config if os.path.isabs(args.config)
                      else os.path.join(ROOT, args.config))
    if args.index is None:
        args.index = cfg.camera.index
    if args.width is None:
        args.width = cfg.camera.width
    if args.height is None:
        args.height = cfg.camera.height
    if args.fps is None:
        args.fps = cfg.camera.fps
    if args.backend is None:
        args.backend = getattr(cfg.camera, "backend", "auto") or "auto"
    print("摄像头 index=%d  %dx%d  backend=%s" % (args.index, args.width,
                                                 args.height, args.backend))

    cap = open_cap(args.index, args.width, args.height, args.fps, args.backend)
    if cap is None:
        print("打不开摄像头 %d。先跑 check_camera.py 看编号是否有误。" % args.index)
        return 1
    try:
        rc = 0
        if args.apply is not None or args.live or args.auto:
            if args.apply is not None and args.save:
                save_cfg(args, args.apply)
            if not args.no_show:
                rc = do_preview(cap, args, args.apply)
            elif args.apply is not None:
                set_manual(cap, True)
                cap.set(cv2.CAP_PROP_EXPOSURE, float(args.apply))
                got = measure(cap, args.warm, args.frames)
                if got:
                    print("曝光 %.1f → 亮度 %.0f 对比度 %.0f 过曝 %.1f%%"
                          % (args.apply, got[0], got[1], got[2] * 100))
        else:
            rc = do_sweep(cap, args)
        return rc
    finally:
        cap.release()


if __name__ == "__main__":
    sys.exit(main())