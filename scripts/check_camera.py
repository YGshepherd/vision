"""找摄像头：列出能出图的编号，实测帧率、亮度，并存一张样张。

    run.cmd scripts\\check_camera.py
    run.cmd scripts\\check_camera.py --max 5
    run.cmd scripts\\check_camera.py --index 1 --no-save

说明：探测不存在的编号时，OpenCV 会打印一堆 WARN/ERROR（DSHOW、obsensor 等），
那是底层后端在挨个试，不代表摄像头坏了-----本脚本会把它们的日志压掉。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

OUT = os.path.join(ROOT, "out")


def silence_opencv() -> None:
    """把 OpenCV 的 WARN/ERROR 日志压掉，只留我们自己的输出。"""
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
    except Exception:
        pass
    try:
        cv2.setLogLevel(0)
    except Exception:
        pass


def measure_fps(cap, n: int = 30) -> float:
    for _ in range(6):          # 预热：头几帧常常是黑的或很慢
        cap.read()
    t0 = time.perf_counter()
    got = 0
    for _ in range(n):
        ok, _ = cap.read()
        if ok:
            got += 1
    dt = time.perf_counter() - t0
    return got / dt if dt > 0 and got else 0.0


def verdict(mean: float, std: float) -> str:
    if mean > 215:
        return "过曝：画面接近全白，颜色几乎判不出来 → 别对着窗户/灯，或降低曝光"
    if mean < 45:
        return "过暗：颜色阈值会漂 → 补光，或提高曝光"
    if std < 25:
        return "对比度低：画面发灰，目标边界不明显 → 换个背景或调光照"
    return "正常"


def probe(index: int, backend: int, backend_name: str):
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap.release()
        return None
    ok, frame = False, None
    for _ in range(8):
        ok, frame = cap.read()
        if ok and frame is not None:
            break
        time.sleep(0.04)
    if not ok or frame is None:
        cap.release()
        return None
    fps = measure_fps(cap)
    info = {
        "index": index,
        "backend": backend_name,
        "w": frame.shape[1],
        "h": frame.shape[0],
        "fps": fps,
        "mean": float(frame.mean()),
        "std": float(frame.std()),
        "frame": frame,
    }
    cap.release()
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=3, help="扫描到哪个编号为止")
    ap.add_argument("--index", type=int, default=None, help="只看某一个编号")
    ap.add_argument("--no-save", action="store_true", help="不保存样张（默认存到 out/）")
    args = ap.parse_args()

    silence_opencv()
    os.makedirs(OUT, exist_ok=True)
    indices = [args.index] if args.index is not None else range(args.max)
    backends = []
    try:
        from vision.pipeline import camera_backend
        prefer = camera_backend()
        backends.append(("PREFER", prefer))
    except Exception:
        prefer = cv2.CAP_ANY
    if not any(b[1] == cv2.CAP_ANY for b in backends):
        backends.append(("DEFAULT", cv2.CAP_ANY))

    found = []
    for i in indices:
        hit = None
        for name, be in backends:
            print("尝试摄像头 %d (%s) ..." % (i, name), end=" ", flush=True)
            info = probe(i, be, name)
            if info is None:
                print("没有")
                continue
            print("OK")
            hit = info
            break
        if hit:
            found.append(hit)

    print("-" * 64)
    if not found:
        print("没找到可用摄像头。依次检查：")
        print("  1) 是否被微信/腾讯会议/浏览器/OBS 占用（关掉再试）")
        print("  2) 笔记本是否有物理遮挡开关或 Fn 键禁用")
        print("  3) 设备管理器 → 摄像头 里是否有黄色感叹号")
        print("  4) 用 --max 5 再多扫几个编号")
        return 1

    for info in found:
        print("index=%d  backend=%s  %dx%d  实测 %.1f fps" % (
            info["index"], info["backend"], info["w"], info["h"], info["fps"]))
        print("  亮度 %.0f  对比度 %.0f  → %s" % (info["mean"], info["std"],
                                                 verdict(info["mean"], info["std"])))
        if not args.no_save:
            path = os.path.join(OUT, "cam_%d.jpg" % info["index"])
            cv2.imwrite(path, info["frame"])
            print("  样张：%s" % os.path.relpath(path, ROOT))

    best = max(found, key=lambda x: x["fps"])
    print("-" * 64)
    print("下一步：")
    print("  run.cmd scripts\\tune_color.py --index %d     # 先标颜色阈值" % best["index"])
    print("  run.cmd scripts\\run_camera.py --index %d     # 再跑实时跟踪" % best["index"])
    if best["fps"] < 20:
        print("提示：%.1f fps 偏低，把分辨率降到 640x480 通常能到 30fps" % best["fps"])
    return 0


if __name__ == "__main__":
    sys.exit(main())