"""查摄像头到底支持哪些手动控制（曝光/增益/白平衡）。

    run.cmd scripts\\check_controls.py --index 0

为什么需要它：
  不是所有 UVC 摄像头都认 CAP_PROP_EXPOSURE。有的驱动只给增益，
  有的要换个后端（DSHOW / MSMF）才生效，有的干脆锁死自动。
  与其在赛场上抓瞎，不如现在把底摸清。

输出三部分：
  1) 各后端能否打开、默认参数值
  2) 自动 vs 手动 下画面亮度差多少（差得多说明手动挡确实生效）
  3) 增益是否可调（曝光锁不住时的退路）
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


def silence() -> None:
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
    except Exception:
        pass
    try:
        cv2.setLogLevel(0)
    except Exception:
        pass


def backends() -> list[tuple[str, int]]:
    out = []
    for name in ("CAP_DSHOW", "CAP_MSMF", "CAP_ANY"):
        v = getattr(cv2, name, None)
        if v is not None:
            out.append((name.replace("CAP_", ""), v))
    return out


PROPS = [
    ("AUTO_EXPOSURE", cv2.CAP_PROP_AUTO_EXPOSURE),
    ("EXPOSURE", cv2.CAP_PROP_EXPOSURE),
    ("GAIN", cv2.CAP_PROP_GAIN),
    ("BRIGHTNESS", cv2.CAP_PROP_BRIGHTNESS),
    ("CONTRAST", cv2.CAP_PROP_CONTRAST),
    ("AUTO_WB", cv2.CAP_PROP_AUTO_WB),
    ("WB_TEMP", cv2.CAP_PROP_WB_TEMPERATURE),
]


def get_all(cap) -> dict[str, float]:
    d = {}
    for name, prop in PROPS:
        try:
            d[name] = float(cap.get(prop))
        except Exception:
            d[name] = float("nan")
    return d


def measure(cap, warm: int = 6, n: int = 4) -> float | None:
    for _ in range(warm):
        if not cap.read()[0]:
            return None
    vals = []
    for _ in range(n):
        ok, f = cap.read()
        if ok:
            vals.append(f.mean())
    return float(np.mean(vals)) if vals else None


def try_open(index: int, be: int, w: int, h: int):
    cap = cv2.VideoCapture(index, be)
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    if measure(cap, 3, 2) is None:
        cap.release()
        return None
    return cap


def probe(index: int, name: str, be: int, w: int, h: int) -> None:
    cap = try_open(index, be, w, h)
    print("=" * 66)
    if cap is None:
        print("[%s] 打不开" % name)
        return
    try:
        print("[%s] 打开成功  %dx%d" % (name, int(cap.get(3)), int(cap.get(4))))
        d0 = get_all(cap)
        print("  默认：", "  ".join("%s=%g" % (k, v) for k, v in d0.items()))

        base = measure(cap)
        print("  自动曝光亮度：%.1f" % base if base else "  自动曝光读不到")

        # 手动挡：两种数值约定都试，看哪个真的改变画面
        trials = []
        for label, auto_v, expo_v in (
            ("DSHOW手动(0.25)+expo=-6", 0.25, -6.0),
            ("DSHOW手动(0.25)+expo=-2", 0.25, -2.0),
            ("V4L2手动(1)+expo=1/64", 1.0, 0.0156),
            ("V4L2手动(1)+expo=1/8", 1.0, 0.125),
        ):
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, auto_v)
            cap.set(cv2.CAP_PROP_EXPOSURE, expo_v)
            m = measure(cap)
            trials.append((label, m))

        print("  手动曝光试验：")
        for label, m in trials:
            flag = "  ← 有反应" if (m is not None and base is not None and abs(m - base) > 8) else ""
            print("    %-26s 亮度 %s%s" % (label, "%.1f" % m if m else "读不到", flag))

        spread = [m for _, m in trials if m is not None]
        if spread and base is not None:
            if max(spread) - min(spread) > 15 or abs(np.mean(spread) - base) > 15:
                print("  结论：手动曝光【可用】")
            else:
                print("  结论：手动曝光【无效】，这个驱动不认")

        # 增益退路
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, d0.get("AUTO_EXPOSURE", 0.75))
        for g in (0, 64, 128, 200):
            cap.set(cv2.CAP_PROP_GAIN, float(g))
            m = measure(cap)
            trials.append(("gain=%d" % g, m))
        gains = [(l, m) for l, m in trials if l.startswith("gain=")]
        valid = [m for _, m in gains if m is not None]
        if valid and (max(valid) - min(valid) > 10):
            print("  结论：增益【可用】（曝光锁不住时靠它降亮度）")
        else:
            print("  结论：增益【无效】")
    finally:
        cap.release()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=None, help="默认取配置文件里的 camera.index")
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--backends", default="", help="只测指定后端，如 DSHOW,MSMF")
    args = ap.parse_args()

    from vision.config import Config
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    if args.index is None:
        args.index = cfg.camera.index
    if args.width is None:
        args.width = cfg.camera.width
    if args.height is None:
        args.height = cfg.camera.height
    print("检查摄像头 index=%d %dx%d（来自配置）" % (args.index, args.width, args.height))

    silence()
    want = {b.strip().upper() for b in args.backends.split(",") if b.strip()}
    for name, be in backends():
        if want and name not in want:
            continue
        probe(args.index, name, be, args.width, args.height)

    print("=" * 66)
    print("补充：摄像头厂商自己的工具（罗技 G HUB、Windows 设置→相机）")
    print("      里改的曝光会被驱动记住，脚本锁不住时可以用它兜底。")
    return 0


if __name__ == "__main__":
    sys.exit(main())