"""模拟 ESP32-S3 中转板：发 MJPEG 视频流 + 收 UDP 控制帧 + 回传 `$S`。

    # 单独跑（然后浏览器打开 http://127.0.0.1:8080/stream 能看到画面）
    run.cmd scripts\\mock_esp32.py

    # 配合 run_net.py 联调
    run.cmd scripts\\mock_esp32.py --fps 25
    run.cmd scripts\\run_net.py --host 127.0.0.1 --mode target

存在的意义：真板子没到之前，PC 侧的收流/解码/下发/回传全都能先验证，
省得硬件到了才发现协议对不上。场景里画了一张"黑框 A4"，连靶纸识别一起测。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vision import gcode, protocol  # noqa: E402


def make_scene(w: int, h: int, t: float) -> np.ndarray:
    """合成场景：灰底 + 一张带黑框的 A4 + 一个移动的红块。"""
    img = np.full((h, w, 3), 95, np.uint8)
    # A4（内框比例 190:277），放在画面中间偏右
    pw, ph = int(h * 0.52), int(h * 0.76)
    cx, cy = int(w * 0.58), int(h * 0.50)
    x0, y0 = cx - pw // 2, cy - ph // 2
    b = max(5, ph // 30)                      # 约 10mm 胶布
    cv2.rectangle(img, (x0, y0), (x0 + pw, y0 + ph), (28, 28, 28), -1)
    cv2.rectangle(img, (x0 + b, y0 + b), (x0 + pw - b, y0 + ph - b), (238, 238, 238), -1)
    # 纸面网格（给肉眼判断透视/尺度）
    for k in range(1, 10):
        y = y0 + b + (ph - 2 * b) * k // 10
        cv2.line(img, (x0 + b, y), (x0 + pw - b, y), (208, 208, 208), 1)
    # 移动的红块：模拟要跟踪的目标
    bx = int((0.5 + 0.35 * np.sin(t * 1.2)) * w)
    by = int((0.5 + 0.22 * np.cos(t * 0.9)) * h)
    cv2.circle(img, (bx, by), max(14, h // 24), (30, 30, 205), -1)
    cv2.putText(img, "MOCK ESP32-S3  t=%.1fs" % t, (10, 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2, cv2.LINE_AA)
    return img


class _StreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "MockEsp32S3/1.0"

    def log_message(self, fmt, *args):        # 静音，别刷屏
        pass

    def do_GET(self):
        srv = self.server
        if self.path.startswith("/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            # 必须按渲染帧号节流：否则会把同一帧以几百 fps 重发，
            # 客户端看到的"帧率"就完全失真（真板子是按相机帧率发的）
            last = -1
            try:
                while not srv.stop_evt.is_set():
                    cnt, jpg = srv.latest()
                    if cnt == last:
                        time.sleep(0.002)
                        continue
                    last = cnt
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(("Content-Length: %d\r\n\r\n" % len(jpg)).encode())
                    self.wfile.write(jpg)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
        elif self.path.startswith("/status"):
            body = json.dumps(srv.status(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)


class MockEsp32:
    """一个进程内可跑的假中转板，测试脚本直接 import 用。"""

    def __init__(self, video_port: int = 8080, cmd_port: int = 5001,
                 g_port: int = 5002, fps: float = 25.0,
                 width: int = 640, height: int = 480,
                 feedback_hz: float = 20.0, echo_to: str = "",
                 echo_port: int = 5003) -> None:
        self.video_port = video_port
        self.cmd_port = cmd_port
        self.g_port = g_port
        self.fps = fps
        self.width, self.height = width, height
        self.feedback_hz = feedback_hz
        self.echo_to = echo_to
        self.echo_port = echo_port

        self.stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._jpg = b""
        self._count = 0
        self.v_frames = 0
        self.rx_v = 0
        self.rx_g = 0
        self.last_v: dict | None = None
        self.last_g: dict | None = None
        self._httpd = None
        self._threads = []
        self._udp = []
        self._echo_sock = None

    # ---------------- 生命周期 ----------------
    def start(self) -> "MockEsp32":
        self._threads.append(threading.Thread(target=self._render, daemon=True))
        self._threads.append(threading.Thread(target=self._udp_rx, daemon=True))
        if self.feedback_hz > 0:
            self._threads.append(threading.Thread(target=self._feedback, daemon=True))
        self._httpd = ThreadingHTTPServer(("0.0.0.0", self.video_port), _StreamHandler)
        self._httpd.stop_evt = self.stop_evt
        self._httpd.latest = self.latest
        self._httpd.status = self.status
        self._threads.append(threading.Thread(target=self._httpd.serve_forever,
                                              kwargs={"poll_interval": 0.1}, daemon=True))
        for t in self._threads:
            t.start()
        return self

    def stop(self) -> None:
        self.stop_evt.set()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
            except Exception:
                pass
        for s in self._udp:
            try:
                s.close()
            except Exception:
                pass
        if self._echo_sock is not None:
            try:
                self._echo_sock.close()
            except Exception:
                pass
        for t in self._threads:
            t.join(timeout=1.0)

    # ---------------- 视频 ----------------
    def latest(self) -> tuple[int, bytes]:
        with self._lock:
            return self._count, self._jpg

    def _render(self) -> None:
        period = 1.0 / max(0.5, self.fps)
        nxt = time.perf_counter()
        t0 = time.perf_counter()
        while not self.stop_evt.is_set():
            t = time.perf_counter() - t0
            img = make_scene(self.width, self.height, t)
            ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok:
                with self._lock:
                    self._jpg = buf.tobytes()
                    self._count += 1
                self.v_frames += 1
            nxt += period
            d = nxt - time.perf_counter()
            if d > 0:
                time.sleep(d)
        cv2.destroyAllWindows()

    # ---------------- UDP 收控制帧 ----------------
    def _udp_rx(self) -> None:
        """用 select 事件驱动收包。

        不能用阻塞 recvfrom：两个端口各阻塞 200 ms，100 Hz 的下发会瞬间把
        内核缓冲区打满（实测 344 帧只收到 23 帧）。真固件里也是 select。
        """
        import select as _select

        socks = []
        for port in (self.cmd_port, self.g_port):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 18)
                s.bind(("0.0.0.0", port))
                s.setblocking(False)
                socks.append((port, s))
                self._udp.append(s)
            except OSError as exc:
                print("UDP %d 绑定失败：%s" % (port, exc))
        while not self.stop_evt.is_set():
            try:
                ready, _, _ = _select.select([s for _, s in socks], [], [], 0.05)
            except Exception:
                continue
            for s in ready:
                port = self.cmd_port if socks and s is socks[0][1] else self.g_port
                for _ in range(64):          # 每次尽量把缓冲排空
                    try:
                        data, addr = s.recvfrom(2048)
                    except BlockingIOError:
                        break
                    except Exception:
                        break
                    text = data.decode("ascii", "ignore").strip()
                    if port == self.cmd_port:
                        msg = protocol.decode(text)
                        if msg:
                            self.rx_v += 1
                            self.last_v = msg
                            self._maybe_echo(addr, text)
                    else:
                        msg = gcode.decode_g(text)
                        if msg:
                            self.rx_g += 1
                            self.last_g = msg

    def _maybe_echo(self, addr, text: str) -> None:
        """模拟"转发给 STM32 并拿回 $S"：按固定频率回传实际角度。"""
        if not self.echo_to:
            return
        if self._echo_sock is None:
            self._echo_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._echo_sock.sendto(text.encode("ascii"), (self.echo_to, self.echo_port))
        except Exception:
            pass

    def _feedback(self) -> None:
        """向上位机回传 `$S`：把最近一次指令当作"实际角度"（带一点滞后噪声）。"""
        if not self.echo_to:
            return
        period = 1.0 / max(1.0, self.feedback_hz)
        nxt = time.perf_counter()
        seq = 0
        last = None
        while not self.stop_evt.is_set():
            with self._lock:
                msg = self.last_v
            if msg is not None:
                last = msg
            if last is not None:
                yaw = float(last.get("yaw_rate", 0.0))
                pitch = float(last.get("pitch_rate", 0.0))
                pkt = protocol.encode_s(seq, yaw, pitch, 0)
                try:
                    if self._echo_sock is None:
                        self._echo_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    self._echo_sock.sendto(pkt, (self.echo_to, self.echo_port))
                    seq += 1
                except Exception:
                    pass
            nxt += period
            d = nxt - time.perf_counter()
            if d > 0:
                time.sleep(d)

    def status(self) -> dict:
        return {
            "video_frames": self.v_frames,
            "rx_v": self.rx_v,
            "rx_g": self.rx_g,
            "last_v": self.last_v,
            "last_g": self.last_g,
        }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video-port", type=int, default=8080)
    ap.add_argument("--cmd-port", type=int, default=5001)
    ap.add_argument("--g-port", type=int, default=5002)
    ap.add_argument("--fps", type=float, default=25.0)
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--echo-to", default="", help="把收到的控制帧回显给该地址（测反馈用）")
    ap.add_argument("--echo-port", type=int, default=5003)
    ap.add_argument("--duration", type=float, default=0.0)
    args = ap.parse_args()

    srv = MockEsp32(args.video_port, args.cmd_port, args.g_port, args.fps,
                    args.width, args.height, echo_to=args.echo_to,
                    echo_port=args.echo_port).start()
    print("模拟 ESP32-S3 已启动")
    print("  视频流   http://127.0.0.1:%d/stream" % args.video_port)
    print("  状态     http://127.0.0.1:%d/status" % args.video_port)
    print("  $V 接收  udp %d     $G 接收  udp %d" % (args.cmd_port, args.g_port))
    print("按 Ctrl+C 结束")
    t0 = time.time()
    try:
        while True:
            time.sleep(2.0)
            print("  视频帧 %d   收到 $V %d   $G %d"
                  % (srv.v_frames, srv.rx_v, srv.rx_g))
            if args.duration and time.time() - t0 >= args.duration:
                break
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())