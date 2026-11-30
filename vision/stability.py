"""目标稳定性判定 + 状态机（电赛评分最容易丢分的地方）。

核心思想：单帧识别结果永远是"脏"的，不能直接拿去控制云台。
    这里用最近 N 帧做统计，只有在"命中率、抖动、置信度、颜色一致性"
    四个指标同时达标时才允许输出 LOCKED。

抖动不是直接算中心点的标准差——那样匀速运动的目标也会被判成"抖"。
    正确做法是对中心点序列做一次线性拟合，看残差 RMS：
    匀速直线运动的残差≈0，来回抖动的残差很大。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple

import numpy as np

from .config import StabilityCfg
from .tracker import Track


class State(str, Enum):
    SEARCHING = "SEARCHING"
    DETECTED = "DETECTED"
    TRACKING = "TRACKING"
    STABLE = "STABLE"
    LOCKED = "LOCKED"
    LOST = "LOST"


@dataclass
class Sample:
    frame: int
    t: float
    cx: float
    cy: float
    conf: float
    color: str


@dataclass
class TrackStats:
    n: int = 0
    hits_ratio: float = 0.0
    jitter_px: float = 999.0
    color_ratio: float = 0.0
    conf_mean: float = 0.0
    speed_px_s: float = 0.0


@dataclass
class TargetStatus:
    state: State = State.SEARCHING
    track: Optional[Track] = None
    stats: Optional[TrackStats] = None
    aim: Optional[Tuple[float, float]] = None
    valid: bool = False
    reason: str = ""
    locked_id: Optional[int] = None
    locked_since: Optional[float] = None
    switches: int = 0
    primary_id: Optional[int] = None
    coasting: bool = False


class _Observer:
    def __init__(self, window: int):
        self.samples: deque = deque(maxlen=window)
        self.last_frame = -1

    def push(self, sample: Optional[Sample]) -> None:
        self.samples.append(sample)

    def stats(self, min_samples: int = 5) -> TrackStats:
        pts = [s for s in self.samples if s is not None]
        n = len(pts)
        st = TrackStats(n=n)
        if not pts:
            return st
        st.hits_ratio = n / float(len(self.samples))
        confs = np.array([p.conf for p in pts], dtype=np.float64)
        st.conf_mean = float(confs.mean())
        colors = [p.color for p in pts if p.color and p.color != "UNKNOWN"]
        if colors:
            vals, counts = np.unique(colors, return_counts=True)
            st.color_ratio = float(counts.max() / len(pts))
        if n >= min_samples:
            frames = np.array([p.frame for p in pts], dtype=np.float64)
            xs = np.array([p.cx for p in pts], dtype=np.float64)
            ys = np.array([p.cy for p in pts], dtype=np.float64)
            rx = _resid(frames, xs)
            ry = _resid(frames, ys)
            st.jitter_px = float(np.sqrt(np.mean(rx ** 2 + ry ** 2)))
            st.speed_px_s = float(np.hypot(np.polyfit(frames, xs, 1)[0],
                                           np.polyfit(frames, ys, 1)[0])) * 60.0
        return st


def _resid(t: np.ndarray, v: np.ndarray) -> np.ndarray:
    a, b = np.polyfit(t, v, 1)
    return v - (a * t + b)


class TargetManager:
    """从多条轨迹里选出一个"主目标"，并维护它的状态机。"""

    def __init__(self, cfg: StabilityCfg):
        self.cfg = cfg
        self.obs: Dict[int, _Observer] = {}
        self.primary_id: Optional[int] = None
        self.state = State.SEARCHING
        self.state_t = 0.0
        self.miss_time = 0.0
        self.streak = 0
        self.switch_streak = 0
        self.switch_candidate: Optional[int] = None
        self.locked_since: Optional[float] = None
        self.switches = 0
        self.primary_miss_time = 0.0
        self.frames_since_seen = 0
        self._last_t = 0.0

    def _obs_for(self, tid: int) -> _Observer:
        if tid not in self.obs:
            self.obs[tid] = _Observer(self.cfg.window)
        return self.obs[tid]

    def reset(self) -> None:
        self.__init__(self.cfg)

    def update(self, tracks: List[Track], frame_idx: int, t: float,
               dt: float, frame_size: Tuple[int, int]) -> TargetStatus:
        cfg = self.cfg
        self._last_t = t
        alive = {tr.track_id: tr for tr in tracks}

        # 1) 为每条轨迹积累样本；没出现的轨迹补 None（保证命中率分母正确）
        for tid in list(self.obs.keys()):
            ob = self.obs[tid]
            tr = alive.get(tid)
            if tr is not None and tr.misses == 0:
                ob.push(Sample(frame_idx, t, tr.center[0], tr.center[1], tr.conf, tr.color))
            elif tr is not None or tid == self.primary_id:
                ob.push(None)
        for tid, tr in alive.items():
            if tid not in self.obs and tr.misses == 0:
                self.obs[tid] = _Observer(cfg.window)
                self.obs[tid].push(Sample(frame_idx, t, tr.center[0], tr.center[1], tr.conf, tr.color))

        # 2) 清理长时间不出现的观测器
        for tid in [k for k, v in self.obs.items() if len(v.samples) == 0 and k != self.primary_id]:
            del self.obs[tid]

        # 3) 选主目标（带迟滞，避免两个同分目标来回抢）
        primary = alive.get(self.primary_id) if self.primary_id is not None else None
        visible_primary = primary is not None and primary.misses == 0
        # 主目标暂时消失时先"守"一段时间，绝不因为一帧漏检就换目标
        self.primary_miss_time = 0.0 if visible_primary else self.primary_miss_time + dt

        best = self._pick(tracks, frame_size)
        if self.primary_id is None:
            if best is not None:
                self._adopt(best[0], t)
        elif self.primary_miss_time > cfg.hold_s:
            if best is not None and best[0] != self.primary_id:
                self._adopt(best[0], t)
        elif visible_primary and best is not None and best[0] != self.primary_id:
            cur_score = self._score(primary, frame_size) + cfg.lock_bonus
            if best[1] > cur_score * cfg.switch_margin:
                self._count_switch(best[0])
            else:
                self.switch_streak = 0
        else:
            self.switch_streak = 0

        if self.switch_streak >= 4:
            self._adopt(self.switch_candidate, t)
            self.switch_streak = 0

        tr = alive.get(self.primary_id) if self.primary_id is not None else None
        visible = tr is not None and tr.misses == 0

        # 4) 状态机
        stats = self.obs[self.primary_id].stats() if self.primary_id in self.obs else TrackStats()
        if not visible:
            self.miss_time += dt
            if self.state in (State.LOCKED, State.STABLE, State.TRACKING) and self.miss_time >= cfg.lost_timeout_s:
                self._enter(State.LOST, t)
            if self.state == State.LOST and self.miss_time > 2.0:
                self.primary_id = None
                self._enter(State.SEARCHING, t)
        else:
            self.miss_time = 0.0
            self.frames_since_seen = 0
            self._advance(tr, stats, t)

        aim = None
        track = None
        if tr is not None:
            if visible:
                aim, track = tr.center, tr
            elif self.miss_time <= self.cfg.coast_s:
                # 只允许"盲跟"很短时间：超过 150ms 的预测基本是在追鬼影，
                # 继续按预测位置甩云台，只会把目标甩出视野
                aim, track = tr.project(dt), tr
        return TargetStatus(
            state=self.state, track=track, stats=stats, aim=aim,
            valid=self.state in (State.STABLE, State.LOCKED) and visible,
            reason=self._reason(stats), locked_id=self.primary_id if self.state == State.LOCKED else None,
            locked_since=self.locked_since, switches=self.switches,
            primary_id=self.primary_id, coasting=track is not None and not visible,
        )

    # ---------- 内部 ----------
    def _advance(self, tr: Track, st: TrackStats, t: float) -> None:
        cfg = self.cfg
        color_ok = st.color_ratio >= cfg.color_consistency or tr.color == "UNKNOWN"
        conf_ok = st.conf_mean >= cfg.min_conf
        quality_ok = st.hits_ratio >= cfg.min_hits_ratio and st.jitter_px <= cfg.max_jitter_px and color_ok

        if self.state in (State.SEARCHING, State.LOST):
            self._enter(State.DETECTED, t)
            return
        if self.state == State.DETECTED:
            if tr.hits >= 3 and st.hits_ratio >= 0.5 and conf_ok:
                self._enter(State.TRACKING, t)
            return
        if self.state == State.TRACKING:
            if quality_ok and st.conf_mean >= cfg.min_conf * 0.9:
                self._enter(State.STABLE, t)
            return
        if self.state == State.STABLE:
            if st.hits_ratio >= cfg.lock_hits_ratio and st.jitter_px <= cfg.lock_jitter_px and color_ok and conf_ok:
                self.streak += 1
                if self.streak >= cfg.lock_frames:
                    self.locked_since = t
                    self._enter(State.LOCKED, t)
            else:
                self.streak = 0
                if st.hits_ratio < 0.45 or st.jitter_px > cfg.max_jitter_px * 2:
                    self._enter(State.TRACKING, t)
            return
        if self.state == State.LOCKED:
            if not (st.hits_ratio >= cfg.min_hits_ratio * 0.8 and st.jitter_px <= cfg.max_jitter_px * 1.5 and conf_ok):
                self.streak = 0
                self._enter(State.STABLE, t)

    def _enter(self, state: State, t: float) -> None:
        if state != self.state:
            self.state = state
            self.state_t = t
            if state != State.LOCKED:
                self.locked_since = None
            self.streak = 0

    def _adopt(self, tid: int, t: float) -> None:
        if self.primary_id is not None and tid != self.primary_id:
            self.switches += 1
        self.primary_id = tid
        self.miss_time = 0.0
        self.primary_miss_time = 0.0
        self._enter(State.DETECTED, t)

    def _count_switch(self, tid: int) -> None:
        if self.switch_candidate != tid:
            self.switch_candidate = tid
            self.switch_streak = 0
        self.switch_streak += 1

    def _score(self, tr: Track, frame_size: Tuple[int, int]) -> float:
        w, h = frame_size
        cx, cy = tr.center
        d = float(np.hypot(cx - w / 2, cy - h / 2)) / (0.5 * float(np.hypot(w, h)))
        area_n = min(1.0, tr.area / (0.01 * w * h + 1e-6))
        return 0.5 * tr.conf + 0.3 * area_n + 0.2 * (1.0 - min(d, 1.0))

    def _pick(self, tracks: List[Track], frame_size: Tuple[int, int]) -> Optional[Tuple[int, float]]:
        best = None
        want = self.cfg.preferred_color.upper().strip()
        for tr in tracks:
            if tr.misses != 0 or not tr.confirmed:
                continue
            # 赛题指定了颜色时，只允许该类目标参与竞争
            if want and tr.color != "UNKNOWN" and tr.color != want:
                continue
            s = self._score(tr, frame_size)
            if tr.track_id == self.primary_id:
                s += self.cfg.lock_bonus
            if best is None or s > best[1]:
                best = (tr.track_id, s)
        return best

    def _reason(self, st: TrackStats) -> str:
        cfg = self.cfg
        if self.state == State.SEARCHING:
            return "no target"
        if self.state == State.LOST:
            return "target lost %.2fs" % self.miss_time
        if st.n == 0:
            return "warming up"
        if st.hits_ratio < cfg.min_hits_ratio:
            return "hits %.2f" % st.hits_ratio
        if st.jitter_px > cfg.max_jitter_px:
            return "jitter %.1fpx" % st.jitter_px
        if st.conf_mean < cfg.min_conf:
            return "conf %.2f" % st.conf_mean
        return "ok"