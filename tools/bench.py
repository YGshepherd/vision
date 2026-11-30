"""跑一遍性能基线：不同分辨率 / 颜色空间下的单帧耗时。

    python tools/bench.py
"""
from __future__ import annotations

import os
import statistics
import sys
import time

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from sim.scene import Scene          # noqa: E402
from vision import Config, VisionPipeline  # noqa: E402


def run(w: int, h: int, mode: str, roi: bool, n: int = 60) -> tuple[float, float]:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    cfg.camera.width, cfg.camera.height = w, h
    cfg.color.mode = mode
    cfg.detector.roi_enable = roi
    scene = Scene(w, h, hfov_deg=cfg.control.hfov_deg)
    pipe = VisionPipeline(cfg)
    for i in range(5):
        pipe.step(scene.render(i / 60, 0, 0), i / 60)
    ts = []
    for i in range(n):
        t = i / 60.0
        ts.append(pipe.step(scene.render(t, 0, 0), t).proc_ms)
    return statistics.mean(ts), sorted(ts)[int(n * 0.95)]


def main() -> None:
    print("%-12s %-8s %-6s %8s %8s" % ("分辨率", "颜色空间", "ROI", "mean", "p95"))
    for (w, h) in ((640, 480), (960, 540), (1280, 720), (1920, 1080)):
        for mode in ("hsv", "fused"):
            for roi in (False, True):
                m, p = run(w, h, mode, roi)
                print("%-12s %-8s %-6s %7.2fms %7.2fms" % ("%dx%d" % (w, h), mode,
                                                           "on" if roi else "off", m, p))


if __name__ == "__main__":
    main()