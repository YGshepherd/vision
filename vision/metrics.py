"""运行指标：FPS、端到端延迟、丢失次数。

比赛前一天一定要跑 10 分钟长稳测试，看的是 p95 延迟而不是平均值——
平均值好看、偶发 200ms 卡顿，云台照样会甩。
"""
from __future__ import annotations

from collections import deque
from typing import Dict


class RateMeter:
    def __init__(self, alpha: float = 0.1):
        self.alpha = alpha
        self.fps = 0.0
        self.last_t = None

    def update(self, t: float) -> float:
        if self.last_t is not None:
            dt = t - self.last_t
            if dt > 1e-6:
                inst = 1.0 / dt
                self.fps = inst if self.fps == 0.0 else (1 - self.alpha) * self.fps + self.alpha * inst
        self.last_t = t
        return self.fps


class LatencyMeter:
    def __init__(self, maxlen: int = 600):
        self.buf = deque(maxlen=maxlen)
        self.total = 0

    def add(self, ms: float) -> None:
        self.buf.append(float(ms))
        self.total += 1

    def stats(self) -> Dict[str, float]:
        if not self.buf:
            return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
        xs = sorted(self.buf)
        n = len(xs)
        return {
            "mean": sum(xs) / n,
            "p50": xs[n // 2],
            "p95": xs[min(n - 1, int(n * 0.95))],
            "max": xs[-1],
        }


class Counters:
    def __init__(self):
        self.data: Dict[str, int] = {}

    def hit(self, key: str, n: int = 1) -> None:
        self.data[key] = self.data.get(key, 0) + n