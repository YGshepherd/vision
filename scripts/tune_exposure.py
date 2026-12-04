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
import re
import subprocess
import sys
import time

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


def _v4l2(dev: str, *ctl: str) -> bool:
    """调 v4l2-ctl。没有这个命令就返回 False（不报错，降级处理）。"""
    try:
        subprocess.run(["v4l2-ctl", "-d", dev] + list(ctl),
                       check=True, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _linux_expo_range(dev: str):
    """问驱动要 exposure_time_absolute 的合法范围，别自己瞎猜。"""
    try:
        out = subprocess.check_output(["v4l2-ctl", "-d", dev, "--list-ctrls"],
                                      stderr=subprocess.DEVNULL, text=True, timeout=5)
    except Exception:
        return None
    m = re.search(r"exposure_time_absolute.*?min=(\d+)\s+max=(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _linux_restore_auto(dev: str) -> None:
    """恢复自动曝光。

    V4L2 的控制项会一直留在设备上，扫完不恢复的话，
    下一次开相机还带着这个手动值（踩过：留在 62.6 ms，帧率只有 15.8）。
    """
    _v4l2(dev, "--set-ctrl=auto_exposure=3")


def _set_expo(cap, args, value: float) -> None:
    """设一个手动曝光值。

    Windows 走 cv2（log2 秒）；Linux 走 v4l2-ctl——
    OpenCV 4.5.4 切手动曝光会把帧间隔弄坏（实测 178 这个值：cv2 5 fps，v4l2-ctl 30 fps）。
    """
    if sys.platform.startswith("win"):
        try:
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
            cap.set(cv2.CAP_PROP_EXPOSURE, float(value))
        except Exception:
            pass
        return
    try:
        from vision.pipeline import apply_exposure_linux
        if apply_exposure_linux(args.index, True, float(value),
                                getattr(args, "fps", 30) or 30):
            # v4l2-ctl 用的是另一个 fd，S_PARM 只对自己那条流生效。
            # 切手动曝光后驱动会把帧间隔重置成 1/15 s，必须在 OpenCV 这边重设一次。
            try:
                cap.set(cv2.CAP_PROP_FPS, float(getattr(args, "fps", 30) or 30))
            except Exception:
                pass
            return
    except Exception:
        pass
    try:
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
        cap.set(cv2.CAP_PROP_EXPOSURE, float(value))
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


def open_cap(index: int, w: int, h: int, fps: int, backend: str = "auto",
             fourcc: str = ""):
    cap = cv2.VideoCapture(index, _backend(backend))
    if not cap.isOpened():
        cap.release()
        return None
    # FOURCC 必须先设：不设的话 V4L2 会协商到 YUYV（未压缩），
    # 720P 直接掉到 5~10 fps，后面测出来的帧率全是假的。
    if fourcc:
        try:
            cap.set(cv2.CAP_PROP_FOURCC,
                    cv2.VideoWriter_fourcc(*fourcc[:4].upper().ljust(4)))
        except Exception:
            pass
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    cap.set(cv2.CAP_PROP_FPS, fps)
    try:
        # V4L2 上 1 个缓冲会把帧率砍半（30 → 15），Linux 至少给 2 个
        buf = 1 if sys.platform.startswith("win") else 2
        cap.set(cv2.CAP_PROP_BUFFERSIZE, buf)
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
    """丢掉前 warm 帧（驱动要几帧才应用新参数），再取 n 帧平均。

    顺便量帧率：很多 UVC 相机在暗光下会自动拉长曝光来提亮，
    代价就是帧率掉到 15 甚至 10——这时画面"正常"但根本跑不动，
    所以必须把亮度**和**帧率一起看。
    """
    last = None
    for _ in range(warm):
        ok, f = cap.read()
        if not ok:
            return None
    acc = []
    t0 = time.perf_counter()
    for _ in range(n):
        ok, f = cap.read()
        if not ok:
            continue
        last = f
        acc.append(stats(f))
    dt = time.perf_counter() - t0
    if not acc:
        return None
    arr = np.array(acc)
    fps = len(acc) / dt if dt > 0 else 0.0
    return (float(arr[:, 0].mean()), float(arr[:, 1].mean()),
            float(arr[:, 2].mean()), last, fps)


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
    print("%8s %8s %8s %8s %8s   判定" % ("曝光", "亮度", "对比度", "过曝%", "fps"))
    rows = []
    for v in values:
        _set_expo(cap, args, v)
        got = measure(cap, args.warm, args.frames)
        if got is None:
            print("%8.1f   读取失败" % v)
            continue
        mean, std, clip, frame, fps = got
        flag = verdict(mean, std, clip)
        print("%8.1f %8.1f %8.1f %7.1f%% %7.1f   %s"
              % (v, mean, std, clip * 100, fps, flag))
        rows.append((v, mean, std, clip, frame, fps))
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
    # 帧率也要参与：亮度好看但只有 15 fps 的档位在赛场上没法用
    fast_rows = [r for r in ok_rows if r[5] >= 24.0]
    if fast_rows:
        ok_rows = fast_rows
    elif ok_rows:
        print("注意：没有一档能同时满足亮度和 24 fps 以上。")
        print("      最高帧率只有 %.1f fps —— 瓶颈不是曝光。"
              % max(r[5] for r in ok_rows))
        print("      先试 640x480 看能不能到 30 fps；仍是 5 fps 就是取帧方式的问题。")
    if ok_rows:
        best = min(ok_rows, key=lambda r: abs(r[1] - TARGET_MEAN))
        print("推荐曝光值：%.0f（亮度 %.0f，过曝 %.1f%%，%.1f fps）"
              % (best[0], best[1], best[3] * 100, best[5]))
        run = "./run.sh" if sys.platform.startswith("linux") else "run.cmd"
        print("锁定预览：%s scripts/tune_exposure.py --apply %.0f" % (run, best[0]))
        print("写入配置：%s scripts/tune_exposure.py --apply %.0f --save" % (run, best[0]))
    else:
        print("没有一档既不过曝又不过暗。先改环境（避开窗户/加遮光），再重扫。")
        print("若必须硬扛，选过曝最少的：%.0f" % min(rows, key=lambda r: r[3])[0])
    return 0


def do_preview(cap, args, exposure: float | None):
    """预览：叠加亮度/过曝信息，s 保存配置，q 退出。"""
    if exposure is not None:
        _set_expo(cap, args, exposure)
    else:
        set_manual(cap, not args.auto)

    win = "tune_exposure (s=保存 q=退出)"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)

    def on_expo(x):
        if sys.platform.startswith("win"):
            cap.set(cv2.CAP_PROP_EXPOSURE, float(x) / 10.0)
        else:
            _set_expo(cap, args, float(x) / 10.0)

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
    ap.add_argument("--values", default=None,
                    help="扫描的曝光值列表（逗号分隔）；Windows 用 log2 秒，Linux 用绝对值")
    # 预热要够：切换曝光后驱动会停顿一下（实测约 150 ms），
# 只丢 5 帧（167 ms）会把停顿算进测量，30 fps 被稀释成 14.6。
    ap.add_argument("--warm", type=int, default=10, help="每档丢掉的预热帧")
    ap.add_argument("--frames", type=int, default=12, help="每档测量的帧数")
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

    # 扫描档位要在 index 定下来之后再生成（Linux 要拿 index 去问驱动范围）
    if args.values is None:
        if sys.platform.startswith("win"):
            # Windows(DShow)：log2(秒)，-10 ≈ 1/1024 s … 0 ≈ 1 s
            args.values = "-10,-9,-8,-7,-6,-5,-4,-3,-2,-1,0"
        else:
            # Linux(V4L2)：绝对值。范围必须问驱动，各家不一样
            # （这颗是 10~626，单位 100 µs，默认 156）
            rng = _linux_expo_range("/dev/video%d" % args.index)
            if rng:
                lo, hi = rng
                args.values = ",".join(str(lo + (hi - lo) * i // 11) for i in range(12))
                print("按设备能力扫描曝光：%d ~ %d（单位 100µs = %.1f ~ %.1f ms）"
                      % (lo, hi, lo / 10.0, hi / 10.0))
            else:
                args.values = "10,20,40,80,120,160,240,320,480,626"
    args.values = [float(v) for v in str(args.values).split(",") if str(v).strip()]

    cap = open_cap(args.index, args.width, args.height, args.fps, args.backend,
                   getattr(cfg.camera, "fourcc", "") or "")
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
                _set_expo(cap, args, args.apply)
                got = measure(cap, args.warm, args.frames)
                if got:
                    print("曝光 %.1f → 亮度 %.0f 对比度 %.0f 过曝 %.1f%% %.1f fps"
                          % (args.apply, got[0], got[1], got[2] * 100, got[4]))
        else:
            rc = do_sweep(cap, args)
        return rc
    finally:
        cap.release()
        # 只扫不锁定的时候，扫完必须把自动曝光还回去：
        # V4L2 的控制项是跨进程持久的，留着会把后面的帧率一起拖死。
        if (not sys.platform.startswith("win")
                and args.apply is None and not args.live):
            _linux_restore_auto("/dev/video%d" % args.index)
            print("已恢复自动曝光（扫完不留手动值）")


if __name__ == "__main__":
    sys.exit(main())