"""多目标跟踪：卡尔曼预测 + 贪心 IoU 关联 + 消失后 ID 复用。

电赛里真正要解决的不是"跟踪算法多先进"，而是三件事：
1. 目标短暂被挡 0.2 秒后回来，ID 不能变（否则控制器会以为换了目标）；
2. 两个同色物体交叉时不能互换身份（门限 + 类别/颜色一致性检查）；
3. 计算量要小，1280x720、5 个目标、60fps 下不能吃掉 2ms。

ByteTrack 的完整版（两阶段关联）对 5 个目标没有必要，
这里用 IoU 贪心 + 中心距兜底，效果接近，代码 150 行能讲清楚。
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

from .config import TrackCfg
from .detector import Detection
from .kalman import BoxKalman


def iou(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return float(inter / ua) if ua > 0 else 0.0


@dataclass
class Track:
    track_id: int
    kf: BoxKalman
    cls_name: str = "object"
    hits: int = 1
    misses: int = 0
    age: int = 1
    conf: float = 0.0
    color: str = "UNKNOWN"
    color_ratio: float = 0.0
    area: float = 0.0
    confirmed: bool = False
    color_hist: Counter = field(default_factory=Counter)
    trail: deque = field(default_factory=lambda: deque(maxlen=48))
    last_frame: int = 0
    max_speed: float = 3000.0

    def _clamp_speed(self) -> None:
        vx, vy = self.kf.velocity
        speed = float(np.hypot(vx, vy))
        if speed > self.max_speed > 0:
            k = self.max_speed / speed
            self.kf.x[2, 0] *= k
            self.kf.x[3, 0] *= k

    @property
    def box(self) -> Tuple[float, float, float, float]:
        cx, cy = self.kf.center
        w, h = self.kf.size
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    @property
    def center(self) -> Tuple[float, float]:
        cx, cy = self.kf.center
        return float(cx), float(cy)

    @property
    def velocity(self) -> Tuple[float, float]:
        vx, vy = self.kf.velocity
        return float(vx), float(vy)

    def project(self, t_sec: float) -> Tuple[float, float]:
        cx, cy = self.kf.project(t_sec)
        return float(cx), float(cy)

    def absorb(self, det: Detection) -> None:
        self.kf.update(det.cx, det.cy, det.w, det.h)
        self._clamp_speed()
        self.hits += 1
        self.misses = 0
        self.conf = 0.7 * self.conf + 0.3 * float(det.conf) if self.conf > 0 else float(det.conf)
        self.area = det.area
        if det.color and det.color != "UNKNOWN":
            self.color_hist[det.color] += 1
            while len(self.color_hist) > 1 and sum(self.color_hist.values()) > 64:
                self.color_hist.subtract({min(self.color_hist, key=self.color_hist.get): 1})
                self.color_hist = +self.color_hist
            top, cnt = self.color_hist.most_common(1)[0]
            self.color = top
            self.color_ratio = cnt / max(1, sum(self.color_hist.values()))
        if det.cls_name:
            self.cls_name = det.cls_name
        self.trail.append(self.center)


@dataclass
class _Dead:
    track_id: int
    frame: int
    center: Tuple[float, float]
    cls_name: str
    color: str


class MultiObjectTracker:
    def __init__(self, cfg: TrackCfg):
        self.cfg = cfg
        self.tracks: List[Track] = []
        self._next_id = 1
        self._dead: List[_Dead] = []

    def reset(self) -> None:
        self.tracks.clear()
        self._dead.clear()
        self._next_id = 1

    def update(self, dets: List[Detection], t: float, frame_idx: int,
               dt: float = 1 / 60.0, roi=None) -> List[Track]:
        cfg = self.cfg
        for tr in self.tracks:
            tr.kf.predict(dt)
            tr.age += 1

        pairs = self._associate(dets)
        used_det, used_trk = set(), set()
        for di, ti, _score in pairs:
            self.tracks[ti].absorb(dets[di])
            self.tracks[ti].last_frame = frame_idx
            used_det.add(di)
            used_trk.add(ti)

        for ti, tr in enumerate(self.tracks):
            if ti in used_trk:
                continue
            # 用了 ROI 时，窗口外的目标只是"这一帧没看它"，不是"丢了"
            if roi is not None and not _inside(tr.center, roi):
                continue
            tr.misses += 1

        for di, det in enumerate(dets):
            if di in used_det:
                continue
            tid = self._reuse_id(det, frame_idx)
            kf = BoxKalman(det.cx, det.cy, det.w, det.h,
                           accel_noise=cfg.accel_noise, meas_noise=cfg.meas_noise)
            tr = Track(track_id=tid, kf=kf, cls_name=det.cls_name,
                       conf=det.conf, area=det.area, last_frame=frame_idx,
                       max_speed=cfg.max_speed_px_s)
            if det.color and det.color != "UNKNOWN":
                tr.color = det.color
                tr.color_hist[det.color] = 1
                tr.color_ratio = 1.0
            tr.trail.append(tr.center)
            self.tracks.append(tr)

        survivors: List[Track] = []
        for tr in self.tracks:
            if tr.misses > cfg.max_age:
                self._dead.append(_Dead(tr.track_id, frame_idx, tr.center, tr.cls_name, tr.color))
                continue
            tr.confirmed = tr.hits >= cfg.min_hits and tr.misses <= cfg.max_age
            survivors.append(tr)
        self.tracks = survivors
        self._prune_dead(frame_idx)
        return [t for t in self.tracks if t.misses == 0]

    # ---------- 内部 ----------
    def _associate(self, dets: List[Detection]) -> List[Tuple[int, int, float]]:
        cfg = self.cfg
        cands: List[Tuple[float, int, int]] = []
        for di, det in enumerate(dets):
            dbox = (det.x1, det.y1, det.x2, det.y2)
            for ti, tr in enumerate(self.tracks):
                ov = iou(tr.box, dbox)
                if ov >= cfg.iou_gate:
                    cands.append((ov, di, ti))
                    continue
                # 小目标 IoU 天然很低，用中心距兜底；门限必须跟着目标尺寸走，
                # 固定 120px 会让"幽灵轨迹"跨半个画面抢别人的检测框
                px, py = tr.center
                dist = float(np.hypot(px - det.cx, py - det.cy))
                vx, vy = tr.velocity
                speed = float(np.hypot(vx, vy))
                # 门限 = 目标尺寸 + 150ms 机动量，既容得下快速运动，又不会跨半个画面乱抢
                gate = max(cfg.dist_gate_px * 0.35, 1.1 * max(det.w, det.h), 0.15 * speed)
                if dist <= gate and not _conflict(tr, det):
                    score = 0.45 * (1.0 - dist / max(gate, 1e-6))
                    cands.append((score, di, ti))
        cands.sort(key=lambda c: c[0], reverse=True)
        used_d, used_t = set(), set()
        out: List[Tuple[int, int, float]] = []
        for score, di, ti in cands:
            if di in used_d or ti in used_t:
                continue
            used_d.add(di)
            used_t.add(ti)
            out.append((di, ti, score))
        return out

    def _reuse_id(self, det: Detection, frame_idx: int) -> int:
        cfg = self.cfg
        best: Optional[_Dead] = None
        best_d = 1e9
        for d in self._dead:
            if frame_idx - d.frame > cfg.id_reuse_gap:
                continue
            if not _cls_compatible(d.cls_name, det.cls_name):
                continue
            dist = float(np.hypot(d.center[0] - det.cx, d.center[1] - det.cy))
            if dist <= cfg.id_reuse_px and dist < best_d:
                best, best_d = d, dist
        if best is not None and not any(t.track_id == best.track_id for t in self.tracks):
            self._dead.remove(best)
            return best.track_id
        tid = self._next_id
        self._next_id += 1
        return tid

    def _prune_dead(self, frame_idx: int) -> None:
        gap = self.cfg.id_reuse_gap
        self._dead = [d for d in self._dead if frame_idx - d.frame <= gap]


def _conflict(tr: Track, det: Detection) -> bool:
    if det.color != "UNKNOWN" and tr.color != "UNKNOWN" and det.color != tr.color:
        return True
    return not _cls_compatible(tr.cls_name, det.cls_name)


def _inside(pt: Tuple[float, float], roi) -> bool:
    x0, y0, x1, y1 = roi
    return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1


def _cls_compatible(a: str, b: str) -> bool:
    if not a or not b or a == "object" or b == "object":
        return True
    return a == b