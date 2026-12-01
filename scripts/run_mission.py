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

    # 3b) 走 ESP32-S3 中转（摄像头接电脑，控制走 WiFi）
    run.cmd scripts\\run_mission.py --mode circle --net 192.168.4.1

    # 4) 用摄像头现场找纸，而不是用仿真纸面
    run.cmd scripts\\run_mission.py --mode target --detect --index 0

仿真里那个 `虚拟云台` 加了 20 ms 延时、0.007° 微步量化、30 ms 位置环滞后——
正是这三样让"A=30 mm 的正弦"在闭环下会画歪，所以先看误差有没有过 5 mm 再上硬件。
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import gcode, mission                       # noqa: E402
from vision.config import Config                        # noqa: E402
from vision.paper import detect_paper, draw_paper_debug, synthetic_paper  # noqa: E402
from vision.pipeline import apply_flip                   # noqa: E402
from vision.preview import LiveView                      # noqa: E402
from vision.targeting import Mount, PaperTargeter      # noqa: E402


# ---------------------------------------------------------------- 纸面标定来源
def detect_calib(cfg: Config, tries: int = 40, show: bool = False):
    """开摄像头连拍若干帧，挑一张检测得最稳的纸。show=True 时边找边显示画面。"""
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
    ap.add_argument("--hfov", type=float, default=62.0, help="摄像头水平视场角")
    ap.add_argument("--rate", type=float, default=100.0, help="下发给下位机的频率 Hz")
    ap.add_argument("--approach", type=float, default=0.6, help="起步缓入 s")
    ap.add_argument("--lead-in", type=float, default=0.35,
                    help="绘图前激光关闭的预跑时间 s（让云台先匀速）")
    ap.add_argument("--lead", type=float, default=0.05,
                    help="时间前馈 s，补偿链路延时（默认 50 ms）")
    ap.add_argument("--delay", type=float, default=0.0, help="按下执行前等几秒")
    ap.add_argument("--sim", action="store_true", help="虚拟云台仿真（不接硬件）")
    ap.add_argument("--record", action="store_true", help="只记录不发送")
    ap.add_argument("--serial", default="", help="真实串口，如 COM3")
    ap.add_argument("--net", default="", help="走 ESP32-S3 中转，填它的 IP，如 192.168.4.1")
    ap.add_argument("--g-port", type=int, default=5002, help="$G 目标端口（默认 5002）")
    ap.add_argument("--detect", action="store_true", help="用摄像头现场检测靶纸")
    ap.add_argument("--no-show", action="store_true", help="不开预览窗口")
    ap.add_argument("--index", type=int, default=None,
                    help="摄像头编号；默认用配置里的（外接那台），一般不用给")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    args = ap.parse_args()

    cfg = Config.load(args.config)
    paper = cfg.paper

    # ---- 纸面标定 ----
    if args.index is not None:          # 只在显式指定时才覆盖配置
        cfg.camera.index = args.index
    if args.detect:
        calib = detect_calib(cfg, show=not args.no_show)
        print("摄像头检测到靶纸：重投影 %.2f mm，quad=%s"
              % (calib.reproj_err_mm, np.round(calib.corners, 1).tolist()))
        w = cfg.camera.width
        h = cfg.camera.height
    else:
        calib = synthetic_paper()
        w, h = 1280, 720
        print("使用仿真纸面（1.5 m 外、略微斜看）")

    mount = Mount.from_fov(w, h, args.hfov)
    targeter = PaperTargeter(calib, mount, calib_file=None)
    targeter.set_paper_cfg(paper)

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
    if args.net:
        # 电脑 --WiFi/UDP--> ESP32-S3 --UART--> STM32
        from vision.wifi import UdpGSink
        sink = UdpGSink(args.net, args.g_port)
        if not sink.open():
            print("UDP 打开失败：%s" % sink.error)
            return 1
        print("网络下发 -> %s:%d，%d Hz" % (args.net, args.g_port, args.rate))
    elif args.serial:
        sink = gcode.SerialSink(args.serial, cfg.serial.baud)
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

    runner = mission.MissionRunner(compiled, sink, rate_hz=args.rate,
                                   start_delay_s=args.delay, lead_s=args.lead)

    # 预览窗口：独立线程读摄像头，不参与 100 Hz 播放，慢了也不影响时序。
    # 画面中心的黄色十字就是激光光轴方向，可以直接看云台跟没跟上。
    view = None
    if not args.no_show:
        view = LiveView(cfg, title="视觉 - %s" % plan.name, paper_every=6)
        if view.start():
            view.set_text(["准备", "激光 %s" % ("亮" if sink.ok else "?")])
            print("预览窗口已打开（画面里按 q 只关预览，不打断播放）")
        else:
            print("预览窗口没起来：%s（继续跑）" % view.error)
            view = None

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
        for s in range(int(args.delay), 0, -1):
            print("  %d..." % s, end="", flush=True)
            if view is not None:
                view.set_text(["准备 %d s" % s])
            time.sleep(1.0)
        print()

    t0 = time.perf_counter()
    stats = runner.run(on_frame=on_frame)
    dt = time.perf_counter() - t0          # 只算播放本身，别把关窗口的时间算进去
    if view is not None:
        view.set_text(["完成"])
        time.sleep(0.3)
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