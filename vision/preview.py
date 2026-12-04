"""实时预览窗口：把摄像头画面 + 视觉叠加信息显示在电脑上。

用途：
    打靶/画图时，摄像头装在同一台云台上，画面中心就是激光落点方向。
    一边看叠加画面一边看纸，能立刻判断"是云台没转到位"还是"视觉算错了"。

设计要点：
    · 独立线程读摄像头并显示，主流程（100 Hz 播放）绝不等它，否则会拖慢时序；
    · 纸面检测/光斑检测都比较贵，按帧间隔抽着做，不追求每帧都算；
    · 无窗口环境（headless OpenCV、香橙派没接显示器）自动降级为"只跑不显示"。
"""
from __future__ import annotations

import threading
import time
from typing import List, Optional

import cv2

from .laser import detect_spot
from .paper import detect_paper, draw_paper_debug
from .pipeline import apply_flip, ensure_display, open_camera, read_frame


class LiveView:
    """后台线程显示摄像头画面。

        view = LiveView(cfg)
        view.start()
        while running:
            view.set_text(["瞄准中", "用时 1.2s"])
        view.stop()

    start() 返回 False 表示没打开（摄像头被占用/无窗口），调用方忽略即可。
    """

    def __init__(self, cfg, title: str = "视觉", paper_every: int = 3,
                 laser_every: int = 2, detect_laser: bool = True,
                 window_scale: float = 1.0, undistort=None) -> None:
        self.cfg = cfg
        self.title = title
        self.paper_every = max(1, paper_every)
        self.laser_every = max(1, laser_every)
        self.detect_laser = detect_laser
        self.window_scale = window_scale
        # 有棋盘格内参时先去畸变再检测：跟 run_mission 主流程必须用同一套几何，
        # 否则窗口里锁定的角点和正式计算用的角点不是同一张图上的。
        self.undistort = undistort

        self._cap = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._text: List[str] = []
        self._quit = False
        self._closed = False

        self.ok = False
        self.error = ""
        self.frames = 0
        self.fps = 0.0
        self.paper: Optional[object] = None      # 最近一次检测到的纸面标定
        self.info: dict = {}                     # 最近一次检测的附加信息（score/reproj_mm）
        self.spot = None

    # ---------------- 生命周期 ----------------
    def start(self) -> bool:
        # SSH 进来跑时要先把 DISPLAY 补上，否则窗口根本不会出现在派的屏幕上
        if not ensure_display():
            self.error = "没有图形界面（DISPLAY 为空）"
            return False
        try:
            self._cap = open_camera(self.cfg)
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            return False
        if self._cap is None or not self._cap.isOpened():
            self.error = "摄像头打不开（可能被别的程序占用）"
            return False
        self._thread = threading.Thread(target=self._loop, name="live-view", daemon=True)
        self._thread.start()
        self.ok = True
        return True

    def stop(self) -> None:
        # 可能被 stop() 和 atexit 各调一次；第二次啥也别做，
        # 否则 cv2.destroyWindow 会对已销毁的窗口刷 ERROR。
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
        try:
            cv2.destroyWindow(self.title)
        except Exception:
            pass

    @property
    def quit_pressed(self) -> bool:
        return self._quit

    # ---------------- 叠加信息 ----------------
    def set_text(self, lines: List[str]) -> None:
        with self._lock:
            self._text = list(lines)

    def _text_snapshot(self) -> List[str]:
        with self._lock:
            return list(self._text)

    # ---------------- 主循环 ----------------
    def _loop(self) -> None:
        cfg = self.cfg
        paper_cfg = getattr(cfg, "paper", None)
        n = 0
        fps_t, fps_n = time.perf_counter(), 0
        headless = False

        while not self._stop.is_set():
            ok, frame = read_frame(self._cap)
            if not ok or frame is None:
                time.sleep(0.005)
                continue
            frame = apply_flip(frame, cfg.camera.flip)
            if self.undistort is not None:
                frame = self.undistort.undistort(frame)
            n += 1

            if paper_cfg is not None and n % self.paper_every == 0:
                calib, info = detect_paper(frame, paper_cfg)
                self.paper = calib
                self.info = info
            calib = self.paper
            info = self.info

            if (calib is not None and self.detect_laser
                    and n % self.laser_every == 0):
                try:
                    self.spot = detect_spot(frame)
                except Exception:
                    self.spot = None

            vis = draw_paper_debug(frame, calib, info, paper_cfg) if paper_cfg \
                else frame.copy()

            # 画面中心 = 激光光轴方向（相机与激光同轴）
            h, w = vis.shape[:2]
            cx, cy = w // 2, h // 2
            cv2.line(vis, (cx - 18, cy), (cx + 18, cy), (0, 255, 255), 1, cv2.LINE_AA)
            cv2.line(vis, (cx, cy - 18), (cx, cy + 18), (0, 255, 255), 1, cv2.LINE_AA)
            cv2.circle(vis, (cx, cy), 26, (0, 255, 255), 1, cv2.LINE_AA)

            if self.spot is not None:
                cv2.circle(vis, (int(self.spot.u), int(self.spot.v)), 10,
                           (0, 165, 255), 2, cv2.LINE_AA)
                dx, dy = self.spot.u - cx, self.spot.v - cy
                cv2.putText(vis, "spot dx %+.0f dy %+.0f px" % (dx, dy),
                            (10, vis.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5, (0, 165, 255), 1, cv2.LINE_AA)

            y = 46
            for line in self._text_snapshot():
                cv2.putText(vis, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, (0, 0, 0), 3, cv2.LINE_AA)
                cv2.putText(vis, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, (0, 255, 0), 1, cv2.LINE_AA)
                y += 22

            # 退出提示固定在右下角，全屏时也知道按什么键
            tip = "q 关窗口"
            (tw, th), _ = cv2.getTextSize(tip, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1)
            cv2.putText(vis, tip, (vis.shape[1] - tw - 10, vis.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
            cv2.putText(vis, tip, (vis.shape[1] - tw - 10, vis.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)

            self.frames += 1
            fps_n += 1
            now = time.perf_counter()
            if now - fps_t >= 1.0:
                self.fps = fps_n / (now - fps_t)
                fps_t, fps_n = now, 0

            if not headless:
                try:
                    if self.window_scale != 1.0:
                        vis = cv2.resize(vis, None, fx=self.window_scale,
                                         fy=self.window_scale)
                    cv2.imshow(self.title, vis)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (27, ord("q")):
                        self._quit = True
                        break
                except cv2.error:
                    headless = True      # 无窗口环境，继续跑但不显示
                    self.error = "当前 OpenCV 不支持窗口显示（headless 版）"

        try:
            cv2.destroyWindow(self.title)
        except Exception:
            pass