"""视觉主流程：采集 -> 检测 -> 跟踪 -> 稳定性 -> 瞄准 -> 协议输出。

设计原则：所有模块都能单独替换。
    今天用颜色检测，明天换成 YOLO，后天加深度——主流程一行都不用改。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from .config import Config
from .control import AimCommand, AimController
from .detector import Detection, build_detector
from .metrics import Counters, LatencyMeter, RateMeter
from .stability import State, TargetManager, TargetStatus
from .tracker import MultiObjectTracker, Track


@dataclass
class FrameResult:
    frame: np.ndarray
    detections: List[Detection] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    status: TargetStatus = field(default_factory=TargetStatus)
    cmd: AimCommand = field(default_factory=AimCommand)
    fps: float = 0.0
    proc_ms: float = 0.0
    seq: int = 0
    t: float = 0.0


class VisionPipeline:
    def __init__(self, cfg: Config, detector=None, serial_link=None):
        self.cfg = cfg
        self.detector = detector if detector is not None else build_detector(cfg)
        self.tracker = MultiObjectTracker(cfg.tracker)
        self.targets = TargetManager(cfg.stability)
        self.aim = AimController(cfg.control)
        self.serial = serial_link
        self.rate = RateMeter()
        self.latency = LatencyMeter()
        self.counters = Counters()
        self.seq = 0
        self._last_t: Optional[float] = None
        self._dt = 1.0 / max(1, cfg.camera.fps)
        self._last_status: Optional[TargetStatus] = None

    def _roi(self, status: TargetStatus, w: int, h: int):
        """按预测位置开一个搜索窗：目标跑得快也不会掉出窗口。"""
        tr = status.track
        if tr is None or status.state in (State.SEARCHING, State.LOST):
            return None
        cx, cy = tr.project(self.cfg.control.lead_ms / 1000.0)
        bw, bh = tr.kf.size
        m = max(1.0, self.cfg.detector.roi_margin)
        half_w = max(self.cfg.detector.roi_min_size, bw * m) / 2.0
        half_h = max(self.cfg.detector.roi_min_size * 0.75, bh * m) / 2.0
        x0 = max(0, int(cx - half_w))
        y0 = max(0, int(cy - half_h))
        x1 = min(w, int(cx + half_w))
        y1 = min(h, int(cy + half_h))
        if x1 - x0 < 32 or y1 - y0 < 32:
            return None
        return (x0, y0, x1, y1)

    def step(self, frame: np.ndarray, t: Optional[float] = None) -> FrameResult:
        t0 = time.perf_counter()
        t = t0 if t is None else float(t)
        h, w = frame.shape[:2]
        self.aim.set_frame_size(w, h)

        dt = self._dt if self._last_t is None else max(1e-4, t - self._last_t)
        self._last_t = t
        self._dt = dt

        det = self.cfg.detector
        roi = None
        if det.roi_enable and self._last_status is not None and \
                self.seq % max(1, det.rescan_frames) != 0:
            roi = self._roi(self._last_status, w, h)
        dets = self.detector.detect(
            frame, roi, scale=1.0 if roi is not None else det.scan_scale)
        self.counters.hit("roi_scans" if roi is not None else "full_scans")
        tracks = self.tracker.update(dets, t, self.seq, dt, roi=roi)
        # 注意：管理器要看到"丢失但还没删除"的轨迹，才能判断主目标是短暂遮挡还是真的走了
        status = self.targets.update(self.tracker.tracks, self.seq, t, dt, (w, h))
        cmd = self.aim.update(status, t, dt)

        proc_ms = (time.perf_counter() - t0) * 1000.0
        fps = self.rate.update(t)
        self.latency.add(proc_ms)
        self._last_status = status
        self.counters.hit("frames")
        if status.state == State.LOCKED:
            self.counters.hit("locked_frames")
        if status.state == State.LOST:
            self.counters.hit("lost_events")

        if self.serial is not None:
            from .protocol import encode
            has_target = cmd.target is not None
            u, v = cmd.target if has_target else (None, None)
            ex = cmd.ex_deg if has_target else None
            ey = cmd.ey_deg if has_target else None
            self.serial.publish(encode(
                self.seq, status.state, status.track.track_id if status.track else None,
                status.track.cls_name if status.track else "-",
                status.track.color if status.track else "UNKNOWN",
                u, v, ex, ey, cmd.yaw_rate, cmd.pitch_rate,
                status.stats.conf_mean if status.stats else 0.0,
                proc_ms, status.valid, cmd.search,
            ))

        self.seq += 1
        return FrameResult(frame=frame, detections=dets, tracks=tracks, status=status,
                           cmd=cmd, fps=fps, proc_ms=proc_ms, seq=self.seq - 1, t=t)

    def reset(self) -> None:
        self.tracker.reset()
        self.targets.reset()
        self._last_t = None


def apply_flip(frame, flip):
    """按配置翻转画面。

    摄像头的安装方向千奇百怪：装在云台上倒着、贴着桌面朝上、或者只是想镜像。
    所以 flip 支持这几种写法：
        False / "" / "none"     不翻转
        True  / "h"             水平镜像（沿用老语义，笔记本摄像头最常用）
        "v"                     上下翻转
        "hv" / "180"            旋转 180°（倒装摄像头用这个）
    """
    import cv2

    if not flip:
        return frame
    if flip is True:
        return cv2.flip(frame, 1)
    s = str(flip).strip().lower()
    if s in ("h", "horizontal", "mirror"):
        return cv2.flip(frame, 1)
    if s in ("v", "vertical"):
        return cv2.flip(frame, 0)
    if s in ("hv", "vh", "180", "rotate180"):
        return cv2.flip(frame, -1)
    return frame


def camera_backend(cfg=None) -> int:
    """按平台 + 配置选后端。

    注意：CAP_DSHOW 这个常量在 Linux 版 OpenCV 里也存在，
    所以不能靠 hasattr 判断——必须看平台，否则香橙派上会去调 DirectShow 直接失败。

    Windows 上 DSHOW 和 MSMF 差别巨大：同一个外接 USB 相机，
    DSHOW 跑 720P 只有 10fps（它按 YUY2 协商），MSMF 能给到 30fps。
    所以 CameraCfg.backend 允许强制指定，auto 时仍走 DSHOW（最稳、兼容性最好）。
    """
    import cv2
    import sys

    name = "auto"
    if cfg is not None:
        name = str(getattr(cfg, "backend", "auto") or "auto").lower()

    if sys.platform.startswith("win"):
        if name == "msmf":
            return getattr(cv2, "CAP_MSMF", cv2.CAP_ANY)
        if name == "any":
            return cv2.CAP_ANY
        return getattr(cv2, "CAP_DSHOW", cv2.CAP_ANY)
    if sys.platform.startswith("linux"):
        return getattr(cv2, "CAP_V4L2", cv2.CAP_ANY)
    return cv2.CAP_ANY


def open_camera(cfg: Config):
    """尽量压低延迟地打开摄像头。

    grab/retrieve 分开是关键：USB 摄像头的驱动缓冲里往往压着 2~3 帧旧图，
    只取最新一帧，否则画面比现实晚 100ms，云台一定追不稳。
    """
    import cv2
    import sys

    cap = cv2.VideoCapture(cfg.camera.index, camera_backend(cfg.camera))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.camera.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.camera.height)
    cap.set(cv2.CAP_PROP_FPS, cfg.camera.fps)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, cfg.camera.buffer_size)
    except Exception:
        pass
    if cfg.camera.lock_exposure:
        # Windows(DShow) 0.25=手动；Linux(V4L2) 1=手动。写错这一位会让画面全黑。
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25 if sys.platform.startswith("win") else 1)
        cap.set(cv2.CAP_PROP_EXPOSURE, cfg.camera.exposure)
    if cfg.camera.lock_white_balance:
        cap.set(cv2.CAP_PROP_AUTO_WB, 0)
        cap.set(cv2.CAP_PROP_WB_TEMPERATURE, cfg.camera.wb_temperature)

    # 分辨率对不上就说明打开的不是配置里那台（比如编号漂移又开回了笔记本内置）。
    # 与其让后面所有阈值莫名其妙地失效，不如当场喊出来。
    if cap.isOpened():
        aw, ah = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if (aw, ah) != (cfg.camera.width, cfg.camera.height):
            print("⚠ 摄像头实际分辨率 %dx%d ≠ 配置 %dx%d：可能开错了设备，"
                  "跑 check_camera.py 确认编号" % (aw, ah, cfg.camera.width, cfg.camera.height))
    return cap


def read_frame(cap) -> Tuple[bool, Optional[np.ndarray]]:
    """先 grab 再 retrieve，只保留最新一帧。"""
    if not cap.grab():
        return False, None
    ok, frame = cap.retrieve()
    return ok, frame