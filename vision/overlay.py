"""画面叠加：给现场调试和录像留证据。

电赛现场有个隐藏技巧：把 FPS、延迟、状态、ID 都画在画面上，
调参时一眼就能看出是"丢帧"还是"抖动"，比看日志快 10 倍。
"""
from __future__ import annotations

import cv2
import numpy as np

from .stability import State, TargetStatus
from .tracker import Track

STATE_COLOR = {
    State.SEARCHING: (150, 150, 150),
    State.DETECTED: (0, 220, 255),
    State.TRACKING: (0, 160, 255),
    State.STABLE: (255, 220, 0),
    State.LOCKED: (0, 255, 90),
    State.LOST: (60, 60, 255),
}


def text(img, s: str, org, scale=0.5, color=(255, 255, 255), thick=1, bg=False):
    if bg:
        (tw, th), base = cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        cv2.rectangle(img, (org[0] - 3, org[1] - th - 3), (org[0] + tw + 3, org[1] + base),
                      (0, 0, 0), -1)
    cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def draw_track(img: np.ndarray, tr: Track, primary: bool) -> None:
    x1, y1, x2, y2 = [int(round(v)) for v in tr.box]
    col = (0, 255, 90) if primary else (200, 200, 200)
    cv2.rectangle(img, (x1, y1), (x2, y2), col, 2 if primary else 1)
    label = "#%d %s %s %.2f" % (tr.track_id, tr.cls_name[:10], tr.color, tr.conf)
    text(img, label, (x1 + 2, max(14, y1 - 6)), 0.42, col, 1, bg=True)


def draw_trail(img: np.ndarray, tr: Track, color=(0, 255, 90), max_pts: int = 22) -> None:
    pts = np.array([[int(p[0]), int(p[1])] for p in list(tr.trail)[-max_pts:]], dtype=np.int32)
    if len(pts) >= 2:
        cv2.polylines(img, [pts], False, color, 1, cv2.LINE_AA)


def draw_crosshair(img: np.ndarray, u: float, v: float, color, size=14) -> None:
    u, v = int(u), int(v)
    cv2.line(img, (u - size, v), (u + size, v), color, 1, cv2.LINE_AA)
    cv2.line(img, (u, v - size), (u, v + size), color, 1, cv2.LINE_AA)
    cv2.circle(img, (u, v), 3, color, -1, cv2.LINE_AA)


def draw_hud(img: np.ndarray, status: TargetStatus, fps: float, latency_ms: float,
             extra: str = "") -> None:
    h, w = img.shape[:2]
    col = STATE_COLOR.get(status.state, (255, 255, 255))
    lines = [
        "%s" % status.state.value,
        "FPS %.1f  LAT %.1fms" % (fps, latency_ms),
        "ID %s  %s" % (status.locked_id if status.locked_id is not None else "-", status.reason),
    ]
    if extra:
        lines.append(extra)
    pad = 6
    box_w = 210
    cv2.rectangle(img, (pad, pad), (pad + box_w, pad + 18 * len(lines) + 10), (0, 0, 0), -1)
    cv2.rectangle(img, (pad, pad), (pad + box_w, pad + 18 * len(lines) + 10), col, 1)
    for i, s in enumerate(lines):
        text(img, s, (pad + 8, pad + 20 + 18 * i), 0.46, col if i == 0 else (230, 230, 230))


def draw_center(img: np.ndarray, color=(120, 120, 120)) -> None:
    h, w = img.shape[:2]
    cx, cy = w // 2, h // 2
    cv2.line(img, (cx - 20, cy), (cx + 20, cy), color, 1)
    cv2.line(img, (cx, cy - 20), (cx, cy + 20), color, 1)
    cv2.circle(img, (cx, cy), 3, color, 1)


def draw_lock_reticle(img: np.ndarray, u: float, v: float) -> None:
    u, v = int(u), int(v)
    for r, thick in ((26, 2), (13, 1)):
        cv2.circle(img, (u, v), r, (0, 255, 90), thick, cv2.LINE_AA)
    cv2.line(img, (u - 34, v), (u - 22, v), (0, 255, 90), 1)
    cv2.line(img, (u + 22, v), (u + 34, v), (0, 255, 90), 1)


def draw_result(frame: np.ndarray, res, extra: str = "") -> np.ndarray:
    """一帧结果的完整可视化（脚本和仿真共用）。"""
    out = frame.copy()
    draw_center(out)
    for tr in res.tracks:
        primary = tr.track_id == res.status.primary_id
        if primary:
            draw_trail(out, tr)
        draw_track(out, tr, primary=primary)
    if res.status.aim is not None:
        draw_crosshair(out, res.status.aim[0], res.status.aim[1], (0, 255, 255))
    if res.status.state is State.LOCKED and res.cmd.target is not None:
        draw_lock_reticle(out, res.cmd.target[0], res.cmd.target[1])
    draw_hud(out, res.status, res.fps, res.proc_ms, extra)
    return out