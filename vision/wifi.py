"""WiFi 传输：从 ESP32-S3 收视频流，往下发控制帧。

链路结构（和 docs/ESP32S3-中转方案.md 对应）：

    摄像头 ──DVP──> ESP32-S3 ──WiFi/MJPEG──> 电脑(视觉) ──WiFi/UDP──> ESP32-S3 ──UART──> STM32

为什么上行用 MJPEG-over-HTTP：
    ESP32-S3 自带 JPEG 编码，跑个 `multipart/x-mixed-replace` 的 HTTP 流是
    最省事、最好调试的做法——浏览器直接打开就能看，出问题一眼知道是相机还是网络。
    代价是每帧有 HTTP 头开销（几十字节，可忽略）。

为什么下行用 UDP 而不是 TCP：
    控制帧 50~100 Hz，丢一帧下一帧就顶上（协议本身无状态）。
    换成 TCP，一旦丢包就要等重传（RTT 50~200 ms），云台会"卡住"——
    这个停顿比丢一帧危险得多。

帧序号的用途：接收端只保留最新帧。WiFi 抖动时旧帧会堆积，
    如果按顺序播放，画面会比现实落后几百毫秒，云台必然追飞。
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Optional, Tuple

import cv2
import numpy as np


class MjpegSource:
    """把 ESP32-S3 的 MJPEG 流包装成"像 cv2.VideoCapture 一样"的对象。

        src = MjpegSource("http://192.168.4.1/stream")
        src.open()
        ok, frame = src.read()          # 拿到最新一帧
        ...
        src.release()

    内部用独立线程持续收流，只保留最新一帧（latest-value）。
    上层读多慢都不会积压——宁可丢帧，也不要给云台喂旧画面。
    """

    def __init__(self, url: str, timeout: float = 3.0, reduced: bool = False,
                 reconnect: bool = True) -> None:
        self.url = url
        self.timeout = timeout
        # reduced=True 走 IMREAD_REDUCED_COLOR_2，解码快 4 倍、分辨率减半
        self.reduced = reduced
        self.reconnect = reconnect

        self._sock = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._new = threading.Event()

        self._frame: Optional[np.ndarray] = None
        self._pending: Optional[np.ndarray] = None
        self._consumed = 0
        self._seq = 0
        self._drops = 0
        self.width = 0
        self.height = 0
        self.fps = 0.0
        self.ok = False
        self.error = ""

    # ---------------- 生命周期 ----------------
    def open(self) -> bool:
        if not self._connect():
            return False
        self._thread = threading.Thread(target=self._loop, name="mjpeg-rx", daemon=True)
        self._thread.start()
        return True

    def isOpened(self) -> bool:          # 兼容 cv2 命名，大小写都认
        return self.ok

    def release(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._close_sock()

    close = release

    # ---------------- 读帧（兼容 cv2 语义） ----------------
    def read(self) -> Tuple[bool, Optional[np.ndarray]]:
        self._new.wait(timeout=self.timeout)
        self._new.clear()
        with self._lock:
            f = self._frame
        return (f is not None), f

    def grab(self) -> bool:
        """有比上次更新的帧就返回 True（read_frame 第一步）。"""
        if not self._new.wait(timeout=self.timeout):
            return False
        with self._lock:
            f = self._frame
        if f is None:
            return False
        self._pending = f
        return True

    def retrieve(self) -> Tuple[bool, Optional[np.ndarray]]:
        f, self._pending = self._pending, None
        return (f is not None), f

    def get(self, prop: int) -> float:
        import cv2 as _cv2
        if prop == _cv2.CAP_PROP_FRAME_WIDTH:
            return float(self.width)
        if prop == _cv2.CAP_PROP_FRAME_HEIGHT:
            return float(self.height)
        if prop == _cv2.CAP_PROP_FPS:
            return float(self.fps)
        return 0.0

    def set(self, prop: int, value: float) -> bool:
        return False          # 分辨率由 ESP32 端决定，PC 改不了

    # ---------------- 内部 ----------------
    def _connect(self) -> bool:
        from urllib.parse import urlparse

        u = urlparse(self.url)
        host = u.hostname or ""
        port = u.port or 80
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        try:
            self._sock = socket.create_connection((host, port), timeout=self.timeout)
            self._sock.settimeout(self.timeout)
            req = ("GET %s HTTP/1.0\r\nHost: %s\r\n"
                   "User-Agent: dsh-vision\r\nAccept: */*\r\n\r\n" % (path, host))
            self._sock.sendall(req.encode("ascii"))
            self.ok = True
            self.error = ""
            return True
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False
            self._close_sock()
            return False

    def _close_sock(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _loop(self) -> None:
        buf = b""
        fps_t, fps_n = time.perf_counter(), 0
        while not self._stop.is_set():
            try:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise ConnectionError("对端关闭连接")
            except Exception as exc:
                self.error = str(exc)
                if not self.reconnect or self._stop.is_set():
                    break
                self._close_sock()
                time.sleep(0.5)
                if not self._connect():
                    time.sleep(1.0)
                    continue
                buf = b""
                continue

            buf += chunk
            # 直接按 JPEG 的 SOI/EOI 切帧，比解析 multipart 边界更抗造：
            # 有的固件边界写得不规范，但 JPEG 标记永远是 FFD8 ... FFD9
            while True:
                s = buf.find(b"\xff\xd8")
                if s < 0:
                    buf = buf[-2:]
                    break
                e = buf.find(b"\xff\xd9", s + 2)
                if e < 0:
                    buf = buf[s:]
                    break
                jpg = buf[s:e + 2]
                buf = buf[e + 2:]
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8),
                                   cv2.IMREAD_REDUCED_COLOR_2 if self.reduced
                                   else cv2.IMREAD_COLOR)
                if img is None:
                    continue
                self._push(img)
            # 防止异常流把内存吃光
            if len(buf) > 8 * 1024 * 1024:
                buf = b""

            fps_n += 1
            now = time.perf_counter()
            if now - fps_t >= 1.0:
                self.fps = fps_n / (now - fps_t)
                fps_t, fps_n = now, 0

    def _push(self, img: np.ndarray) -> None:
        with self._lock:
            if self._frame is not None and self._new.is_set():
                self._drops += 1        # 上一帧还没被取走就又来一帧
            self._frame = img
            self.height, self.width = img.shape[:2]
            self._seq += 1
        self._new.set()


class UdpLink:
    """`$V` 帧的下发通道，接口和 protocol.SerialLink 一致，可直接塞进 VisionPipeline。

    VisionPipeline 只要求有 publish(bytes)/ok/close()，所以换传输层不用改主流程。
    """

    def __init__(self, host: str, port: int = 5001) -> None:
        self.host, self.port = host, port
        self._addr = (socket.gethostbyname(host), port)
        self._sock: Optional[socket.socket] = None
        self.ok = False
        self.sent = 0
        self.error = ""

    def open(self) -> bool:
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 16)
            self.ok = True
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False
        return self.ok

    def publish(self, frame: bytes) -> None:
        if not self.ok or self._sock is None:
            return
        try:
            self._sock.sendto(frame, self._addr)
            self.sent += 1
        except Exception as exc:
            self.error = str(exc)
            self.ok = False

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self.ok = False


class UdpGSink:
    """`$G` 帧的下发通道，接口和 gcode.Sink 一致（run_mission 直接换 sink 即可）。"""

    def __init__(self, host: str, port: int = 5002) -> None:
        from . import gcode
        self._gcode = gcode
        self.host, self.port = host, port
        self._addr = (socket.gethostbyname(host), port)
        self._sock: Optional[socket.socket] = None
        self.ok = False
        self.sent = 0
        self.error = ""

    def open(self) -> bool:
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.ok = True
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False
        return self.ok

    def send(self, seq: int, mode: int, yaw: float, pitch: float, laser: bool) -> None:
        if not self.ok or self._sock is None:
            return
        try:
            self._sock.sendto(self._gcode.encode_g(seq, mode, yaw, pitch, laser),
                              self._addr)
            self.sent += 1
        except Exception as exc:
            self.error = str(exc)
            self.ok = False

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self.ok = False


class UdpFeedback:
    """收 ESP32-S3 回传的 `$S`（STM32 实际角度），用来标定链路延时。

    后台线程收包、按行缓存最新值；主流程随时取，不会阻塞。
    """

    def __init__(self, port: int = 5003, bind: str = "0.0.0.0") -> None:
        self.port = port
        self.bind = bind
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.last: Optional[dict] = None
        self.count = 0

    def open(self) -> bool:
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.bind((self.bind, self.port))
            self._sock.settimeout(0.2)
        except Exception:
            return False
        self._thread = threading.Thread(target=self._loop, name="udp-fb", daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        from .protocol import decode_s

        while not self._stop.is_set():
            try:
                data, _ = self._sock.recvfrom(512)
            except Exception:
                continue
            try:
                msg = decode_s(data.decode("ascii", "ignore").strip())
            except Exception:
                msg = None
            if msg:
                msg["t"] = time.perf_counter()
                with self._lock:
                    self.last = msg
                    self.count += 1

    def snapshot(self) -> Optional[dict]:
        with self._lock:
            return dict(self.last) if self.last else None

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass