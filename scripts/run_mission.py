"""打靶 / 画正弦 / 画圆：编译轨迹并按 100 Hz 播放 `$G` 帧。

先在没有云台的情况下把逻辑跑通、把精度量出来，等硬件到了只换发送端：

    # 1) 纯仿真：虚拟云台，量"画得准不准"（不需要任何硬件）
    run.cmd scripts\\run_mission.py --mode circle --radius 80 --sim
    run.cmd scripts\\run_mission.py --mode sine --amplitude 30 --period 1.5 --sim
    run.cmd scripts\\run_mission.py --mode target --sim

    # 2) 只记录不发送（验证流程/时长/点数）
    run.cmd scripts\\run_mission.py --mode sine --record

    # 3) 接真下位机
    run.cmd scripts\\run_mission.py --mode circle --serial COM3

    # 4) 用摄像头现场找纸，而不是用仿真纸面
    run.cmd scripts\\run_mission.py --mode target --detect --index 0

    # 5) 比赛当天：上电标定(≤60 s，规则不计时) → 倒计时 → 执行，全程不按键
    run.cmd scripts\\run_mission.py --auto --mode target --serial /dev/ttyUSB0

仿真里那个 `虚拟云台` 加了 20 ms 延时、0.007° 微步量化、30 ms 位置环滞后——
正是这三样让"A=30 mm 的正弦"在闭环下会画歪，所以先看误差有没有过 5 mm 再上硬件。
"""
from __future__ import annotations

import argparse
import atexit
import math
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vision import gcode, mission, protocol              # noqa: E402
from vision.config import Config                        # noqa: E402
from vision.paper import detect_paper, draw_paper_debug, synthetic_paper  # noqa: E402
from vision.pipeline import apply_flip                   # noqa: E402
from vision.preview import LiveView                      # noqa: E402
from vision.targeting import Mount, PaperTargeter      # noqa: E402


# ---------------------------------------------------------------- 纸面标定来源
def detect_calib(cfg: Config, tries: int = 40, show: bool = False, undistort=None):
    """开摄像头连拍若干帧，挑一张检测得最稳的纸。show=True 时边找边显示画面。

    undistort 传 CameraCalib 时会先去掉镜头畸变再检测——广角镜头（92°）
    画面边缘的直线是弯的，不去畸变量出来的角点会偏。
    """
    from vision.pipeline import open_camera

    cap = open_camera(cfg)
    if not cap.isOpened():
        raise SystemExit("打不开摄像头")
    print("找纸用的摄像头：index=%d  %dx%d  backend=%s"
          % (cfg.camera.index, cfg.camera.width, cfg.camera.height,
             cfg.camera.backend))
    best, best_score = None, -1e9
    win = "找靶纸（对准后等它自动锁定，q 退出）"
    try:
        for i in range(tries):
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            frame = apply_flip(frame, cfg.camera.flip)
            if undistort is not None:
                frame = undistort.undistort(frame)
            calib, info = detect_paper(frame, cfg.paper)
            if calib is not None:
                score = info.get("score", 0.0) - info.get("reproj_mm", 0.0) * 10
                if score > best_score:
                    best, best_score = calib, score
            if show:
                vis = draw_paper_debug(frame, calib, info, cfg.paper)
                cv2.putText(vis, "searching %d/%d  best_score %.1f"
                            % (i + 1, tries, best_score if best else -1),
                            (10, vis.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, (0, 255, 255), 2, cv2.LINE_AA)
                try:
                    cv2.imshow(win, vis)
                    if (cv2.waitKey(1) & 0xFF) in (27, ord("q")):
                        break
                except cv2.error:
                    show = False
    finally:
        cap.release()
        if show:
            try:
                cv2.destroyWindow(win)
            except Exception:
                pass
    if best is None:
        raise SystemExit("没检测到靶纸：把黑框 A4 放进画面，别过曝")
    return best


def wait_paper(view, timeout_s: float = 60.0, confirm: int = 5,
               max_jump_px: float = 2.0, reproj_mm: float = 3.0):
    """在实时画面里等靶纸被「连续稳定」检出，返回 (calib, 用时秒)。

    为什么不单帧检出就开画：单帧可能正好赶上反光或抖动，角点偏几个像素，
    整张纸的坐标就跟着歪，四点打靶直接压线。
    要求连续 confirm 帧角点几乎不动（<max_jump_px），才算真锁住。

    规则允许上电后一次性标定 ≤60 s 且不计入测试时间，所以这里可以从容地等。
    """
    t0 = time.perf_counter()
    streak = 0
    prev_obj, prev_cur = None, None
    last_report = 0.0
    while True:
        dt = time.perf_counter() - t0
        if dt > timeout_s or view.quit_pressed:
            return None, dt
        calib = view.paper
        if calib is None:
            streak = 0
            prev_obj, prev_cur = None, None
        elif calib is not prev_obj:            # 只对"新的一帧检测结果"计数
            cur = np.asarray(calib.corners, dtype=np.float64)
            jump = 0.0 if prev_cur is None else float(np.abs(cur - prev_cur).max())
            if view.info.get("reproj_mm", 9e9) > reproj_mm:
                streak = 0                     # 这张四边形不像纸，重新数
            elif prev_cur is not None and jump > max_jump_px:
                streak = 1                     # 角点在跳，重新数
            else:
                streak += 1
            prev_obj, prev_cur = calib, cur
            if streak >= confirm:
                return calib, dt
        view.set_text([
            "标定中 %.1f s / %.0f s" % (dt, timeout_s),
            "连续稳定 %d/%d 帧" % (streak, confirm),
            "把黑框放满画面，别反光",
        ])
        if dt - last_report >= 2.0:
            last_report = dt
            print("  标定中 %.1f s：连续稳定 %d/%d 帧%s"
                  % (dt, streak, confirm,
                     "" if calib is not None else "（还没看到靶纸）"))
        time.sleep(0.02)


# ---------------------------------------------------------------- 车上的按键
MODE_NAMES = {1: "打靶", 2: "正弦", 3: "画圆", 4: "循迹"}


def key_text_lines(k) -> list:
    """把一帧 `$K` 翻成屏幕上显示的两三行字。"""
    if not k or not k.get("mode"):
        return ["等待按键…", "1打靶  2正弦  3画圆  4循迹"]
    lines = ["按键：%s" % MODE_NAMES.get(k["mode"], "?")]
    if k["mode"] == 2:
        lines.append("A=%s mm    T=%s s"
                     % (k["a_mm"] or "-",
                        ("%.1f" % (k["t_ms"] / 1000.0)) if k["t_ms"] else "-"))
    elif k["mode"] == 3:
        lines.append("R=%s mm" % (k["r_mm"] or "-"))
    lines.append("按 * 开始" if k.get("complete") else "输入中…（# 重输）")
    return lines


def wait_key_frame(ser, view=None, timeout_s: float = 0.0, log=print):
    """从串口等一帧「参数齐全」的 `$K`，返回该帧；超时（或按 Ctrl+C）返回 None。

    期间每收到一帧就刷一次屏——哪怕只输了一位，也让操作员看得见自己按到哪了。
    下位机每 500 ms 补发同一帧，所以不用担心上位机启动晚。
    """
    buf = b""
    t0 = time.perf_counter()
    last_seq = None
    while True:
        if timeout_s > 0 and time.perf_counter() - t0 > timeout_s:
            return None
        try:
            n = ser.in_waiting
            data = ser.read(n if n else 1)
        except Exception as exc:
            log("串口读失败：%s: %s" % (type(exc).__name__, exc))
            return None
        if not data:
            continue
        buf += data
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            text = raw.decode("ascii", "ignore").strip()
            if not text.startswith("$"):
                continue
            k = protocol.decode_k(text)
            if k is None:
                continue
            if k["seq"] != last_seq:          # 同一条重发不重复刷屏
                last_seq = k["seq"]
                log("  按键：%s" % " / ".join(key_text_lines(k)))
            if view is not None:
                view.set_text(key_text_lines(k))
            if k["complete"]:
                return k


def apply_key_frame(args, k) -> str:
    """把按键帧套到命令行参数上，返回一句给人看的摘要。"""
    if k["mode"] == 1:
        args.mode = "target"
        return "打靶：P1→P2→P3→P4"
    if k["mode"] == 4:
        args.mode = "track"
        return "循迹：视觉不参与"
    if k["mode"] == 2:
        a = min(30, max(10, k["a_mm"]))
        t = min(2000, max(1000, k["t_ms"]))
        if (a, t) != (k["a_mm"], k["t_ms"]):
            print("⚠ 按键给的 A/T 超出赛题范围（10~30 mm / 1.0~2.0 s），已按边界取")
        args.mode = "sine"
        args.amplitude = float(a)
        args.period = t / 1000.0
        return "正弦：A=%.0f mm  T=%.1f s" % (a, t / 1000.0)
    if k["mode"] == 3:
        r = min(80, max(30, k["r_mm"]))
        if r != k["r_mm"]:
            print("⚠ 按键给的 R 超出赛题范围（3~8 cm），已按边界取")
        args.mode = "circle"
        args.radius = float(r)
        return "画圆：R=%.0f mm" % r
    raise ValueError("未知模式：%s" % k["mode"])


# ---------------------------------------------------------------- 结果分析
def trace_points(targeter: PaperTargeter, actual) -> np.ndarray:
    """虚拟云台/实机角度 → 纸面落点。"""
    return np.array([targeter.angle_to_paper(y, p) for _, y, p, _ in actual], dtype=np.float64)


def summarize(name: str, pts: np.ndarray, laser: np.ndarray) -> None:
    """报出赛题关心的几何量：正弦幅值/周期跨度、圆的半径与闭合误差。"""
    pick = pts[laser]
    if len(pick) < 8:
        print("  有效落点太少（%d），画不出东西" % len(pick))
        return
    if name == "sine":
        amp = (pick[:, 1].max() - pick[:, 1].min()) / 2.0
        span = pick[:, 0].max() - pick[:, 0].min()
        print("  正弦：幅值 %.2f mm（峰到零）、横跨 %.2f mm" % (amp, span))
        print("        竖直方向重复性 ±%.2f mm（两个周期是否走在同一条带上）"
              % (max(abs(pick[:, 1].max() - amp), abs(pick[:, 1].min() + amp))))
    elif name == "circle":
        r = np.hypot(pick[:, 0], pick[:, 1])
        closure = float(np.hypot(*(pick[-1] - pick[0])))
        print("  圆：半径 平均 %.2f mm  最小 %.2f  最大 %.2f（要求 R±5%%、闭合 ≤5 mm）"
              % (r.mean(), r.min(), r.max()))
        print("      闭合误差 %.2f mm   圆度（半径极差）%.2f mm"
              % (closure, r.max() - r.min()))
    else:
        print("  落点 x %.1f~%.1f mm, y %.1f~%.1f mm"
              % (pick[:, 0].min(), pick[:, 0].max(), pick[:, 1].min(), pick[:, 1].max()))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="circle", choices=["target", "sine", "circle"])
    ap.add_argument("--amplitude", type=float, default=20.0, help="正弦幅值 mm（赛题 10~30）")
    ap.add_argument("--period", type=float, default=1.5, help="正弦周期 s（赛题 1~2）")
    ap.add_argument("--circle-period", type=float, default=8.0,
                    help="画一圈用几秒（赛题上限 50 s，8 s 较稳）")
    ap.add_argument("--radius", type=float, default=50.0, help="圆半径 mm（赛题 30~80）")
    ap.add_argument("--cycles", type=int, default=2)
    ap.add_argument("--dwell", type=float, default=0.25, help="打靶每点停留 s（≥0.2 且 <0.5）")
    ap.add_argument("--travel", type=float, default=0.35, help="打靶两点之间移动 s")
    ap.add_argument("--hfov", type=float, default=None,
                    help="水平视场角；默认用配置里的 control.hfov_deg（现场实测值）")
    ap.add_argument("--rate", type=float, default=100.0, help="下发给下位机的频率 Hz")
    ap.add_argument("--approach", type=float, default=0.6, help="起步缓入 s")
    ap.add_argument("--lead-in", type=float, default=0.35,
                    help="绘图前激光关闭的预跑时间 s（让云台先匀速）")
    ap.add_argument("--lead", type=float, default=0.05,
                    help="时间前馈 s，补偿链路延时（默认 50 ms）")
    ap.add_argument("--auto", action="store_true",
                    help="比赛自动流程：上电标定(≤60 s，规则不计时) → 倒计时 → 执行，全程不按键")
    ap.add_argument("--calib-timeout", type=float, default=60.0,
                    help="自动标定最多等多少秒（规则允许 60 s 且不计入测试时间）")
    ap.add_argument("--calib-confirm", type=int, default=5,
                    help="连续多少帧角点几乎不动才认为锁定（防单帧抖动的假检出）")
    ap.add_argument("--delay", type=float, default=None,
                    help="开始前倒计时 s；--auto 时默认 3，否则 0")
    ap.add_argument("--wait-key", dest="wait_keys", action="store_true",
                    help="等车上 4×4 键盘发来的 $K（模式+A/T/R），收到才开跑；要和 --serial 一起用")
    ap.add_argument("--key-timeout", type=float, default=0.0,
                    help="等按键最多几秒，0=一直等")
    ap.add_argument("--sim", action="store_true", help="虚拟云台仿真（不接硬件）")
    ap.add_argument("--record", action="store_true", help="只记录不发送")
    ap.add_argument("--serial", default="", help="真实串口，如 COM3")
    ap.add_argument("--detect", action="store_true", help="用摄像头现场检测靶纸")
    ap.add_argument("--no-show", action="store_true", help="不开预览窗口")
    ap.add_argument("--index", type=int, default=None,
                    help="摄像头编号；默认用配置里的（外接那台），一般不用给")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    args = ap.parse_args()
    if args.delay is None:
        # 自动模式给 3 s 倒计时：裁判据此掐表；手动调试不耽误时间
        args.delay = 3.0 if args.auto else 0.0
    if args.auto:
        args.detect = True      # 自动模式必须现场找纸，不然没有坐标可打

    cfg = Config.load(args.config)
    paper = cfg.paper

    # 标定文件在找纸之前就要加载：有内参的话，检测前要先去掉镜头畸变，
    # 否则量出来的角点坐标和后面的角度换算用的不是同一套几何。
    from vision.calib import CalibFile

    cfg_w, cfg_h = cfg.camera.width, cfg.camera.height
    calib_file = CalibFile.load(os.path.join(ROOT, "config", "calib.json"))
    cam = calib_file.camera
    has_intr = (cam.rms > 0.0 and np.asarray(cam.mtx).shape == (3, 3)
                and tuple(cam.size) == (cfg_w, cfg_h))
    undist = cam if has_intr and args.detect else None

    if args.index is not None:          # 只在显式指定时才覆盖配置（要在开摄像头之前）
        cfg.camera.index = args.index

    # 预览窗口从标定阶段就开着，一路用到播放结束：
    # 裁判看到的是同一个画面（标定中 → 倒计时 → 打靶），不用猜程序在干什么。
    view = None
    if not args.no_show:
        view = LiveView(cfg, title="视觉 - 打靶/绘图", paper_every=2, undistort=undist)
        if not view.start():
            print("预览窗口没起来：%s（继续跑，只是看不到画面）" % view.error)
            view = None
        else:
            # 标定超时/异常退出也要先把预览线程收干净，
            # 否则 Python 直接 teardown daemon 线程，OpenCV 会 "terminate called" core dump。
            atexit.register(view.stop)

    # ---- 纸面标定 ----
    if args.detect:
        if view is not None:
            # 有窗口时从实时流里锁定：不用开两次摄像头，而且裁判能看到过程
            tmo = args.calib_timeout if args.auto else 20.0   # 手动调试不用等满 60 s
            calib, el = wait_paper(view, timeout_s=tmo,
                                   confirm=args.calib_confirm)
            if calib is None:
                raise SystemExit("标定超时（%.0f s 没锁住靶纸）："
                                 "检查黑框是否完整、有没有过曝" % tmo)
            print("标定完成：用时 %.1f s，重投影 %.2f mm，quad=%s"
                  % (el, calib.reproj_err_mm, np.round(calib.corners, 1).tolist()))
            view.paper_every = 6        # 锁完降频，别跟 100 Hz 播放抢 CPU
        else:
            calib = detect_calib(cfg, show=False, undistort=undist)
            print("摄像头检测到靶纸：重投影 %.2f mm，quad=%s"
                  % (calib.reproj_err_mm, np.round(calib.corners, 1).tolist()))
        w = cfg.camera.width
        h = cfg.camera.height
    else:
        calib = synthetic_paper()
        w, h = 1280, 720
        print("使用仿真纸面（1.5 m 外、略微斜看）")

    # ---- 相机模型：有内参就用内参，没有才退回视场角估算 ----
    if has_intr:
        mount = Mount.from_intrinsics(cam.mtx)
        print("相机模型：棋盘格内参 fx=%.1f fy=%.1f cx=%.1f cy=%.1f（RMS %.2f px）"
              % (mount.fx, mount.fy, mount.cx, mount.cy, cam.rms))
    else:
        hfov = args.hfov if args.hfov else cfg.control.hfov_deg
        if not args.hfov and abs(hfov - 62.0) < 1e-6:
            print("⚠ control.hfov_deg 还是默认 62°，先跑：")
            print("   ./run.sh scripts/measure_fov.py --dist 1500 --save")
        mount = Mount.from_fov(w, h, hfov)
        print("相机模型：视场角估算 水平 %.1f°（fx=%.0f fy=%.0f）；"
              "想更准就做一遍内参标定" % (hfov, mount.fx, mount.fy))

    # 把 calib.json 传进去：激光同轴偏差和网格补偿才会生效
    targeter = PaperTargeter(calib, mount, calib_file=calib_file)
    targeter.set_paper_cfg(paper)
    if calib_file.laser.residual_px or calib_file.laser.dyaw_deg or calib_file.laser.dpitch_deg:
        print("激光同轴偏差：yaw %+.3f°  pitch %+.3f°" %
              (calib_file.laser.dyaw_deg, calib_file.laser.dpitch_deg))
    if getattr(calib_file.grid, "ready", False):
        print("网格补偿：已启用")

    # ---- 车上按键：模式和 A/T/R 都从 4×4 键盘来（赛题要求按键切换）----
    ser = None
    if args.wait_keys:
        if not args.serial:
            raise SystemExit("--wait-key 要和 --serial 一起用：按键在下位机，经同一条串口回传")
        try:
            import serial
            # "://" 是 pyserial 的虚拟口（loop:// 等），调试时不用接硬件
            if "://" in args.serial:
                ser = serial.serial_for_url(args.serial, cfg.serial.baud,
                                            timeout=0.05, write_timeout=0.02)
            else:
                ser = serial.Serial(args.serial, cfg.serial.baud,
                                    timeout=0.05, write_timeout=0.02)
        except Exception as exc:
            raise SystemExit("串口打不开：%s: %s" % (type(exc).__name__, exc))
        print("等车上按键：1 打靶 / 2 正弦 / 3 画圆 / 4 循迹，输完按 * 开始")
        if view is not None:
            view.set_text(key_text_lines(None))
        try:
            key = wait_key_frame(ser, view, timeout_s=args.key_timeout)
        except KeyboardInterrupt:
            print("\n已取消")
            ser.close()
            return 1
        if key is None:
            ser.close()
            raise SystemExit("等按键超时（%.0f s）" % args.key_timeout)
        print("按键确认：%s" % apply_key_frame(args, key))
        if key["mode"] == 4:
            print("循迹模式：视觉不参与，保持待机")
            if view is not None:
                view.set_text(["循迹模式", "视觉待机"])
                time.sleep(2.0)
            ser.close()
            return 0

    # ---- 生成并编译轨迹 ----
    plan = mission.make_plan(args.mode, paper, amplitude_mm=args.amplitude,
                             period_s=args.period, radius_mm=args.radius,
                             circle_period_s=args.circle_period,
                             cycles=args.cycles, dwell_s=args.dwell,
                             travel_s=args.travel, lead_in_s=args.lead_in)
    compiled = mission.compile_plan(plan, targeter, approach_s=args.approach, rate_hz=200.0)
    st = compiled.stats()

    print("-" * 66)
    print("模式 %-7s 时长 %.2f s（含缓入 %.2f s）  采样 %d 点 @200 Hz"
          % (plan.name, compiled.duration, args.approach, len(compiled.t)))
    print("最大角速度 yaw %.1f / pitch %.1f °/s    最大角加速度 yaw %.0f / pitch %.0f °/s²"
          % (st["v_yaw"], st["v_pitch"], st["a_yaw"], st["a_pitch"]))
    if max(st["a_yaw"], st["a_pitch"]) > 2000:
        print("  ⚠ 角加速度超过 2000 °/s²，直驱俯仰轴容易失步，调大 --approach 或加长 --travel")
    geo = mission.verify_geometry(compiled, targeter)
    print("几何自洽性：指令角度反算回纸面，最大 %.3f mm / RMS %.3f mm"
          % (geo["max_mm"], geo["rms_mm"]))

    # ---- 选接收端 ----
    turret = None
    if args.serial:
        sink = gcode.SerialSink(args.serial, cfg.serial.baud, ser=ser)
        if not sink.open():
            print("串口打开失败：%s" % sink.error)
            print("→ 先用 --sim 或 --record 跑通逻辑")
            return 1
        print("串口 %s 已连接，%d Hz 下发" % (args.serial, args.rate))
    elif args.sim:
        turret = gcode.VirtualTurret()
        sink = turret
        print("虚拟云台：延时 20 ms、微步 0.007°、位置环 30 ms")
    else:
        sink = gcode.RecordSink()
        print("只记录不发送（%d Hz）" % args.rate)

    # 倒计时由下面那个循环带着画面一起做，这里不能再加一遍 start_delay_s，
    # 否则 3 s 会等两次，"实际耗时"也会多出 3 s。
    runner = mission.MissionRunner(compiled, sink, rate_hz=args.rate,
                                   start_delay_s=0.0, lead_s=args.lead)

    # 预览窗口在标定阶段就建好了（独立线程读摄像头，不参与 100 Hz 播放，
    # 慢了也不影响时序）。画面中心的黄色十字就是激光光轴方向。
    if view is not None:
        view.set_text(["就绪：%s" % plan.name, "激光 %s" % ("可发" if sink.ok else "未连接")])

    def on_frame(t, yaw, pitch, laser):
        if view is None:
            return
        view.set_text([
            "%s  @%d Hz" % (plan.name, args.rate),
            "t = %.2f / %.2f s" % (t, compiled.duration),
            "yaw %+.2f°   pitch %+.2f°" % (yaw, pitch),
            "激光 %s" % ("亮" if laser else "灭"),
        ])

    if args.delay > 0:
        for s in range(int(math.ceil(args.delay)), 0, -1):
            print("  %d..." % s, end="", flush=True)
            if view is not None:
                view.set_text(["标定完成 ✓", "倒计时 %d" % s, "马上开始，别碰小车"])
            time.sleep(1.0)
        print()
    print("===== 开始（裁判从这里计时）=====", flush=True)

    t0 = time.perf_counter()
    stats = runner.run(on_frame=on_frame)
    dt = time.perf_counter() - t0          # 只算播放本身，别把关窗口的时间算进去
    if view is not None:
        view.set_text(["完成", "%.2f s / 计划 %.2f s" % (dt, compiled.duration)])
        time.sleep(1.5 if args.auto else 0.3)   # 让裁判看清结果再关窗
        view.stop()
    print("-" * 66)
    print("播放完成：%d 帧 / 计划 %.2f s / 实际 %.2f s（迟到 %d 帧）"
          % (stats["frames"], stats["elapsed"], dt, stats["late"]))

    # ---- 验收 ----
    if turret is not None:
        actual = turret.actual
        lz = np.array([a[3] for a in actual], dtype=bool)
        pts = trace_points(targeter, actual)
        err = mission.trace_error(compiled, targeter, actual)
        print("落点误差：最大 %.2f mm  p95 %.2f mm  RMS %.2f mm（判定线 5 mm）"
              % (err["max_mm"], err["p95_mm"], err["rms_mm"]))
        print("实测几何：")
        summarize(plan.name, pts, lz)
        bad = err["max_mm"] > 5.0
        print("结论：%s" % ("✗ 超差，先查标定和延时" if bad else "✓ 在 5 mm 内"))
    elif isinstance(sink, gcode.RecordSink) and sink.frames:
        fr = sink.frames
        on = sum(1 for f in fr if f["laser"])
        print("记录 %d 帧，其中激光点亮 %d 帧（%.2f s）"
              % (len(fr), on, on / max(1e-6, args.rate)))
        print("样例帧：%s" % gcode.encode_g(0, fr[0]["mode"], fr[0]["yaw"],
                                            fr[0]["pitch"], fr[0]["laser"]).decode().strip())

    if isinstance(sink, gcode.SerialSink):
        print("下位机收帧 %d，错误：%s" % (sink.sent, sink.error or "无"))
        sink.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())