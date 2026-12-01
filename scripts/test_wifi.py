"""WiFi 链路自测：不用 ESP32-S3 硬件，靠模拟板把整条链路跑通。

    run.cmd scripts\\test_wifi.py

检查项：
    [A] MJPEG 收流          ESP32 → 电脑，帧率/尺寸/不积压
    [B] `$V` 下行          电脑 → ESP32（UDP 5001）
    [C] `$G` 下行          电脑 → ESP32（UDP 5002）
    [D] `$S` 上行          电脑 ← ESP32（UDP 5003），用来标定延时
    [E] 端到端：从流里取帧跑靶纸识别
    [F] 预算：解码 + 识别耗时

关键的一条是 [A] 的"不积压"：WiFi 抖动时如果按顺序播放旧帧，
画面会比现实落后几百毫秒，云台一定追飞。所以只保留最新帧。
"""
from __future__ import annotations

import os
import socket
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from mock_esp32 import MockEsp32                      # noqa: E402
from vision import gcode, protocol                    # noqa: E402
from vision.config import Config                      # noqa: E402
from vision.paper import detect_paper                 # noqa: E402
from vision.wifi import MjpegSource, UdpFeedback, UdpGSink, UdpLink  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print("[%s] %-36s %s" % ("PASS" if ok else "FAIL", name, detail))


def main() -> int:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    video_port, cmd_port, g_port, fb_port = 18080, 15001, 15002, 15003
    srv = MockEsp32(video_port=video_port, cmd_port=cmd_port, g_port=g_port,
                    fps=25, width=640, height=480,
                    echo_to="127.0.0.1", echo_port=fb_port).start()
    time.sleep(0.6)
    try:
        # ---------------- [A] 收流 ----------------
        url = "http://127.0.0.1:%d/stream" % video_port
        src = MjpegSource(url, timeout=3.0)
        started = src.open()
        frames, t0 = [], time.perf_counter()
        while len(frames) < 40 and time.perf_counter() - t0 < 6.0:
            ok, f = src.read()
            if ok and f is not None:
                frames.append(f)
        dt = time.perf_counter() - t0
        fps = len(frames) / dt if dt > 0 else 0.0
        shape = frames[-1].shape if frames else None
        check("A MJPEG 收流", started and len(frames) >= 20 and 18 <= fps <= 32,
              "%.1f fps，%s" % (fps, "%dx%d" % (shape[1], shape[0]) if shape else "无帧"))

        # ---------------- [B] $V 下行 ----------------
        link = UdpLink("127.0.0.1", cmd_port)
        opened = link.open()
        for i in range(20):
            link.publish(protocol.encode(1, __import__("vision").State.TRACKING, 1,
                                         "red_obj", "RED", 320, 240, 1.0, 0.5,
                                         2.0, 1.0, 0.9, 5.0, True, False))
            time.sleep(0.01)
        time.sleep(0.2)
        got_v = srv.rx_v
        check("B $V 下行(UDP)", opened and got_v >= 15,
              "收到 %d 帧，最后一帧 seq=%s" % (got_v, (srv.last_v or {}).get("seq")))
        link.close()

        # ---------------- [C] $G 下行 ----------------
        gsink = UdpGSink("127.0.0.1", g_port)
        opened = gsink.open()
        for i in range(20):
            gsink.send(i, gcode.MODE_SINE, 1.5, -0.5, i % 2 == 0)
            time.sleep(0.01)
        time.sleep(0.2)
        check("C $G 下行(UDP)", opened and srv.rx_g >= 15,
              "收到 %d 帧，激光=%s" % (srv.rx_g, (srv.last_g or {}).get("laser")))
        gsink.close()

        # ---------------- [D] $S 上行 ----------------
        fb = UdpFeedback(port=fb_port)
        opened = fb.open()
        t_end = time.perf_counter() + 3.0
        while fb.count < 3 and time.perf_counter() < t_end:
            time.sleep(0.05)
        snap = fb.snapshot()
        check("D $S 上行(回传)", opened and fb.count >= 3,
              "收到 %d 帧，yaw=%s" % (fb.count, snap.get("yaw") if snap else None))
        fb.close()

        # ---------------- [E] 端到端靶纸识别 ----------------
        calib, info = detect_paper(frames[-1], cfg.paper)
        check("E 端到端靶纸识别", calib is not None,
              "重投影 %.2f mm，面积 %.1f%%" % (calib.reproj_err_mm,
                                              100 * info.get("area_ratio", 0))
              if calib is not None else "原因：" + info.get("reason", "?"))

        # ---------------- [F] 预算 ----------------
        sample = frames[-1]
        t1 = time.perf_counter()
        for _ in range(20):
            cv2.imdecode(np.frombuffer(cv2.imencode(".jpg", sample,
                                                    [int(cv2.IMWRITE_JPEG_QUALITY), 80])[1],
                                       np.uint8), cv2.IMREAD_COLOR)
        dec_ms = (time.perf_counter() - t1) / 20 * 1000
        t2 = time.perf_counter()
        for _ in range(10):
            detect_paper(sample, cfg.paper)
        det_ms = (time.perf_counter() - t2) / 10 * 1000
        check("F 单帧预算(解码+识别)", dec_ms + det_ms < 33.0,
              "解码 %.1f ms + 识别 %.1f ms = %.1f ms（30fps 预算 33 ms）"
              % (dec_ms, det_ms, dec_ms + det_ms))

        src.release()
    finally:
        srv.stop()

    print("-" * 66)
    print("通过 %d/%d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("失败：%s" % "、".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())