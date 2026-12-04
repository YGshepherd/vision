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


def v4l2_device(index: int) -> str:
    return "/dev/video%d" % index


def v4l2_ctl(index: int, *ctl: str) -> bool:
    """调 v4l2-ctl 设控制项。没有这个命令就返回 False，由调用方退回 OpenCV。"""
    import shutil
    import subprocess

    if not shutil.which("v4l2-ctl"):
        return False
    try:
        subprocess.run(["v4l2-ctl", "-d", v4l2_device(index)] + list(ctl),
                       check=True, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def apply_exposure_linux(index: int, lock: bool, value: float,
                         fps: int = 30) -> bool:
    """在 Linux 上设置曝光，返回 True 表示已用 v4l2-ctl 处理完毕。

    为什么要走 v4l2-ctl 而不是 cv2.set(CAP_PROP_EXPOSURE)：
      OpenCV 4.5.4 的 V4L2 后端切手动曝光时会把帧间隔一起弄坏——
      同一台相机、同样 exposure=178，走 cv2 只有 5 fps，走 v4l2-ctl 是 30 fps。

    为什么还要 --set-parm：
      切到手动曝光后，驱动会把 timeperframe 重置成 1/15 s（实测 14.6 fps）。
      必须显式再设一次帧率，否则永远只有一半帧率。
    """
    if lock and value >= 1:
        v = int(min(value, 626))
        return v4l2_ctl(index,
                        "--set-ctrl=auto_exposure=1",
                        "--set-ctrl=exposure_time_absolute=%d" % v,
                        "--set-parm=%d" % int(max(1, fps)))
    return v4l2_ctl(index, "--set-ctrl=auto_exposure=3")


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


def ensure_display() -> bool:
    """Linux 上通过 SSH 跑时，DISPLAY 往往没设，imshow 会直接失败。

    这里检测本地有没有 X/Wayland 会话，有就把 DISPLAY/XAUTHORITY 补上，
    让"SSH 里敲命令、派自己的屏幕出画面"这条路能用。
    返回 True 表示当前进程应该能开窗口。
    """
    import os
    import sys

    if not sys.platform.startswith("linux"):
        return True
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return True
    for n in (0, 1):
        if os.path.exists("/tmp/.X11-unix/X%d" % n):
            os.environ["DISPLAY"] = ":%d" % n
            xauth = os.path.expanduser("~/.Xauthority")
            if os.path.exists(xauth):
                os.environ.setdefault("XAUTHORITY", xauth)
            print("已连接本地显示 DISPLAY=:%d（窗口会出现在派的屏幕上）" % n)
            return True
    print("⚠ 没检测到图形界面（DISPLAY 为空）：加 --no-show，或直接在派的桌面终端里运行")
    return False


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

    backend = camera_backend(cfg.camera)
    used_index = cfg.camera.index
    cap = cv2.VideoCapture(used_index, backend)

    # Linux 上 USB 相机几乎总是 /dev/video0（index 0），而 Windows 上外接那台是 1。
    # 配置里的编号跨平台对不上时，与其让用户以为"相机坏了"，不如扫一遍并明确告知。
    if not cap.isOpened() and sys.platform.startswith("linux"):
        cap.release()
        for i in range(5):
            if i == cfg.camera.index:
                continue
            probe = cv2.VideoCapture(i, backend)
            if probe.isOpened():
                print("⚠ 配置的 camera.index=%d 打不开，改用 index=%d"
                      % (cfg.camera.index, i))
                print("  建议固化：./run.sh scripts/config_set.py camera.index %d" % i)
                cap = probe
                used_index = i
                break
            probe.release()

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.camera.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.camera.height)
    cap.set(cv2.CAP_PROP_FPS, cfg.camera.fps)
    # FOURCC 必须在分辨率之前设：V4L2 只有在选格式时才会重算可用帧率档位
    if getattr(cfg.camera, "fourcc", ""):
        try:
            cap.set(cv2.CAP_PROP_FOURCC,
                    cv2.VideoWriter_fourcc(*cfg.camera.fourcc[:4].upper().ljust(4)))
        except Exception:
            pass
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.camera.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.camera.height)
    cap.set(cv2.CAP_PROP_FPS, cfg.camera.fps)
    try:
        # Linux(V4L2) 上 1 个缓冲会把帧率砍半（实测 30 → 15）：
        # 单缓冲没有流水线，取帧和解码不能重叠。至少给 2 个。
        buf = cfg.camera.buffer_size
        if sys.platform.startswith("linux"):
            buf = max(2, int(buf))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, buf)
    except Exception:
        pass
    win = sys.platform.startswith("win")
    # V4L2 的控制项是**跨进程持久**的：上一次手动曝光设成什么样，下次开相机还是那样。
    # 所以不能只在 lock_exposure 时才动它——不锁的时候也必须显式恢复自动，
    # 否则一次"扫曝光"就会把相机永久留在某个极端值上（实测留在 62.6ms，
    # 所有分辨率都只有 15.8 fps，找了一下午）。
    if win:
        if cfg.camera.lock_exposure:
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)    # DShow 手动挡
            cap.set(cv2.CAP_PROP_EXPOSURE, cfg.camera.exposure)   # log2(秒)
    else:
        # V4L2 的曝光一律走 v4l2-ctl：OpenCV 4.5.4 切手动曝光会把帧间隔弄坏。
        expo = cfg.camera.exposure
        manual = cfg.camera.lock_exposure and expo >= 1
        if not apply_exposure_linux(used_index, cfg.camera.lock_exposure, expo,
                                    cfg.camera.fps):
            # 没有 v4l2-ctl 就退回 OpenCV（帧率可能掉，但至少能用）
            if manual:
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
                cap.set(cv2.CAP_PROP_EXPOSURE, min(expo, 626))
            else:
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 3)
        if manual and expo > 330:
            print("⚠ Linux 曝光 %.0f（%.1f ms）超过 1/30 s，帧率会掉到 30 以下"
                  % (expo, expo / 10.0))
        if cfg.camera.lock_exposure and not manual:
            print("⚠ Linux 下 exposure=%.1f 是 Windows 的 log2 写法，已恢复自动曝光；"
                  "用 ./run.sh scripts/tune_exposure.py 重新标一次" % expo)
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