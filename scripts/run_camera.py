"""接 USB 摄像头跑实时识别与跟踪。

    python scripts/run_camera.py                     # 只用颜色检测
    python scripts/run_camera.py --serial COM3       # 同时向下位机发目标信息
    python scripts/run_camera.py --record out/cam.mp4
    python scripts/run_camera.py --config config/track_red.json

按键：q / ESC 退出，s 存一张当前画面，r 重置跟踪。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config, VisionPipeline, open_camera, read_frame  # noqa: E402
from vision.paper import detect_paper, draw_paper_debug  # noqa: E402
from vision.pipeline import apply_flip, ensure_display  # noqa: E402
from vision import overlay                                          # noqa: E402
from vision.protocol import SerialLink                              # noqa: E402

WIN_NAME = "vision  |  q / ESC 退出"


def draw_hint(vis):
    """把按键说明画在画面左下角，全屏时也能看见怎么退出。"""
    txt = "q / ESC 退出    s 存图    r 重置跟踪"
    y = vis.shape[0] - 12
    cv2.putText(vis, txt, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(vis, txt, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1, cv2.LINE_AA)
    return vis


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    ap.add_argument("--index", type=int, default=None, help="摄像头编号，覆盖配置")
    ap.add_argument("--serial", default=None, help="如 COM3 或 /dev/ttyUSB0")
    ap.add_argument("--serial-echo", action="store_true",
                    help="不接硬件：把要发给下位机的帧打印到控制台")
    ap.add_argument("--serial-log", default=None,
                    help="把发送的帧逐行写进文件，便于事后分析")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--record", default=None)
    ap.add_argument("--width", type=int, default=None, help="覆盖配置里的宽度")
    ap.add_argument("--height", type=int, default=None, help="覆盖配置里的高度")
    ap.add_argument("--fps", type=int, default=None, help="覆盖配置里的帧率")
    ap.add_argument("--exposure", type=float, default=None,
                    help="锁定曝光值（越小越暗），例如 --exposure -5；画面过曝时用")
    ap.add_argument("--auto-exposure", action="store_true", help="强制恢复自动曝光")
    ap.add_argument("--no-show", action="store_true")
    ap.add_argument("--color", default=None,
                    help="只跟踪指定颜色，如 RED / GREEN；空字符串表示不限")
    ap.add_argument("--net", default=None,
                    help="ESP32-S3 中转板 IP（如 192.168.4.1），走 WiFi UDP 下发")
    ap.add_argument("--net-port", type=int, default=5001, help="$V 目标端口（默认 5001）")
    ap.add_argument("--paper", action="store_true",
                    help="靶纸黑框模式：识别 A4 黑胶布边框并标出 P1~P4（校赛 A 题）")
    ap.add_argument("--duration", type=float, default=0.0, help="秒，0 表示一直跑")
    args = ap.parse_args()

    cfg = Config.load(args.config)
    if args.index is not None:
        cfg.camera.index = args.index
    if args.width:
        cfg.camera.width = args.width
    if args.height:
        cfg.camera.height = args.height
    if args.fps:
        cfg.camera.fps = args.fps
    if args.auto_exposure:
        cfg.camera.lock_exposure = False
        cfg.camera.lock_white_balance = False
    elif args.exposure is not None:
        cfg.camera.lock_exposure = True
        cfg.camera.exposure = args.exposure
    if args.color is not None:
        cfg.stability.preferred_color = args.color.strip().upper()
    if not args.paper:
        print("只跟踪颜色：%s" % (cfg.stability.preferred_color or "不限"))

    link = None
    echo_path = None
    if args.net:
        # 走 ESP32-S3 中转：电脑 --WiFi/UDP--> ESP32 --UART--> STM32
        from vision.wifi import UdpLink
        link = UdpLink(args.net, args.net_port)
        ok = link.open()
        print("网络下发 -> %s:%d (%s)" % (args.net, args.net_port,
                                         "就绪" if ok else "失败：" + link.error))
    elif args.serial_echo or args.serial_log:
        # 不接硬件也能看协议：把要发的帧原样打出来 / 写文件
        from vision.protocol import encode
        class EchoLink:
            def __init__(self, path=None):
                self.path = path
                self.f = open(path, "a", encoding="utf-8") if path else None
                self.last = 0.0
                self.count = 0
            def publish(self, frame: bytes):
                self.count += 1
                now = time.time()
                text = frame.decode("ascii", "ignore").strip()
                if self.f is not None:
                    self.f.write("%.3f %s\n" % (now, text))
                if now - self.last >= 0.1:      # 控制台 10Hz，避免刷屏
                    self.last = now
                    print("[TX] " + text)
            def close(self):
                if self.f is not None:
                    self.f.close()
        link = EchoLink(args.serial_log)
        print("串口回显模式：不打开真实串口，只打印/记录将要发送的帧")
    elif args.serial:
        cfg.serial.enabled = True
        cfg.serial.port = args.serial
        cfg.serial.baud = args.baud
        link = SerialLink(args.serial, args.baud, cfg.serial.rate_hz)
        ok = link.open()
        print("串口 %s -> %s (%s)" % (args.serial, "已连接" if ok else "未连接", link.error))

    cap = open_camera(cfg)
    if not cap.isOpened():
        print("摄像头打不开：index=%d。检查是否被其它程序占用，或换 --index 1/2" % cfg.camera.index)
        return 1
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print("摄像头 %dx%d @ %.0ffps" % (w, h, cap.get(cv2.CAP_PROP_FPS)))

    pipe = VisionPipeline(cfg, serial_link=link)

    # 窗口要在派的屏幕上出现：SSH 进来跑时 DISPLAY 通常是空的，
    # ensure_display() 会自己找到本地 X 会话并补上。
    if not args.no_show:
        if not ensure_display():
            args.no_show = True
        else:
            try:
                cv2.namedWindow(WIN_NAME, cv2.WINDOW_NORMAL)
                cv2.resizeWindow(WIN_NAME, 960, 540)
                print("窗口已打开，按 q 或 ESC 退出")
            except cv2.error:
                print("窗口打不开（OpenCV 无 GUI 支持），改用文字输出")
                args.no_show = True
    paper_cfg = cfg.paper if args.paper else None
    last_info = {}
    writer = None
    fps_total = 0
    t_start = time.time()
    fps_t, fps_n = time.time(), 0
    try:
        while True:
            ok, frame = read_frame(cap)
            if not ok or frame is None:
                continue
            if cfg.camera.flip:
                frame = apply_flip(frame, cfg.camera.flip)
            if paper_cfg is not None:
                # 靶纸黑框模式：走灰度检测，不走颜色跟踪
                calib, last_info = detect_paper(frame, paper_cfg)
                vis = draw_paper_debug(frame, calib, last_info, paper_cfg)
                res = None
            else:
                res = pipe.step(frame)
                vis = overlay.draw_result(frame, res,
                                          "yaw %+.0f dps  pitch %+.0f" % (res.cmd.yaw_rate, res.cmd.pitch_rate))
            fps_n += 1
            fps_total += 1
            if not args.no_show:
                vis = draw_hint(vis)
            if time.time() - fps_t >= 1.0:
                if paper_cfg is not None:
                    if last_info.get("reason") == "ok":
                        print("fps=%.1f 检出靶纸 面积 %.1f%% 长宽比 %.3f 重投影 %.2fmm"
                              % (fps_n / (time.time() - fps_t),
                                 100.0 * last_info.get("area_ratio", 0.0),
                                 last_info.get("aspect", 0.0),
                                 last_info.get("reproj_mm", 0.0)))
                    else:
                        print("fps=%.1f 未检出靶纸：%s"
                              % (fps_n / (time.time() - fps_t),
                                 last_info.get("reason", "?")))
                else:
                    print("fps=%.1f proc=%.1fms state=%s id=%s reason=%s" % (
                        fps_n / (time.time() - fps_t), res.proc_ms, res.status.state.value,
                        res.status.primary_id, res.status.reason))
                fps_t, fps_n = time.time(), 0

            if args.record:
                if writer is None:
                    os.makedirs(os.path.dirname(os.path.abspath(args.record)), exist_ok=True)
                    writer = cv2.VideoWriter(args.record, cv2.VideoWriter_fourcc(*"mp4v"),
                                             30, (vis.shape[1], vis.shape[0]))
                writer.write(vis)

            if not args.no_show:
                try:
                    cv2.imshow(WIN_NAME, vis)
                    key = cv2.waitKey(1) & 0xFF
                except cv2.error:
                    print("当前 OpenCV 不支持窗口显示（headless 版），请加 --no-show")
                    args.no_show = True
                    continue
                if key in (27, ord("q")):
                    print("已退出（按了 %s）" % ("ESC" if key == 27 else "q"))
                    break
                if key == ord("s"):
                    p = os.path.join(ROOT, "out", "snap_%d.jpg" % int(time.time()))
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    cv2.imwrite(p, vis)
                    print("已保存", p)
                if key == ord("r"):
                    pipe.reset()
                    print("跟踪已重置")

            if args.duration and time.time() - t_start >= args.duration:
                print("已退出（到了 --duration %.0f 秒）" % args.duration)
                break
    except KeyboardInterrupt:
        # SSH 里跑时窗口在派的屏幕上、键盘焦点还在终端，
        # 按 q 传不过去，Ctrl+C 才是实际最常用的退出方式。
        print("\n已退出（Ctrl+C）")
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        if link is not None:
            link.close()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass
    if paper_cfg is not None:
        print("靶纸黑框模式：共处理 %d 帧" % fps_total)
    else:
        stats = pipe.latency.stats()
        print("平均 %.2fms  p95 %.2fms  最大 %.2fms  帧数 %d" % (
            stats["mean"], stats["p95"], stats["max"], pipe.seq))
    return 0


if __name__ == "__main__":
    sys.exit(main())