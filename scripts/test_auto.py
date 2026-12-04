"""自动流程（上电标定 → 倒计时 → 执行）的逻辑测试 —— 不碰摄像头。

比赛当天最容易出问题的不是算法，是"什么时候算标定完了"：
单帧检出就开画，碰上反光/抖动，角点偏几个像素，四点打靶直接压线。
所以 wait_paper 要求「连续 confirm 帧角点几乎不动」才锁定，这里把它的判定拆开测：

    A 单帧检出不算                  —— 假检出不能触发
    B 稳定 N 帧才锁定                —— 正常情况
    C 角点跳变打断连续计数            —— 有人碰小车/相机抖
    D 重投影过大不算                —— 检测到的是别的四边形
    E 一直没有纸必须超时退出          —— 不能卡死在 while 里
"""
from __future__ import annotations

import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from run_mission import wait_paper        # noqa: E402


class FakeCalib:
    def __init__(self, corners, reproj=0.0):
        self.corners = np.asarray(corners, dtype=np.float64)
        self.reproj_err_mm = reproj


BASE = np.array([[560, 340], [640, 342], [638, 470], [558, 468]], dtype=np.float64)


def frame(shift=(0, 0), reproj=0.0, have=True):
    if not have:
        return None, {}
    return FakeCalib(BASE + np.asarray(shift, dtype=np.float64)), {"reproj_mm": reproj}


class FakeView:
    """每次读 .paper 就前进一帧，模拟预览线程的产出。"""

    def __init__(self, frames):
        self.frames = frames
        self.i = 0
        self.quit_pressed = False
        self.texts = []
        self.last = (None, {})

    @property
    def paper(self):
        self.last = self.frames[min(self.i, len(self.frames) - 1)]
        self.i += 1
        return self.last[0]

    @property
    def info(self):
        return self.last[1]

    def set_text(self, lines):
        self.texts.append(list(lines))


def run_case(name, frames, timeout=0.6, confirm=5, expect_lock=None):
    view = FakeView(frames)
    calib, el = wait_paper(view, timeout_s=timeout, confirm=confirm)
    got = calib is not None
    ok = (got == expect_lock) if expect_lock is not None else True
    print("  [%s] %-28s 锁定=%s  用时 %.2f s" % ("PASS" if ok else "FAIL", name, got, el))
    return ok


def main() -> int:
    print("自动标定锁定逻辑（不连摄像头）")
    ok = True
    # A 只闪了一帧就又丢了，confirm=5 不能锁
    ok &= run_case("A 单帧检出不算",
                   [frame()] + [frame(have=False) for _ in range(39)],
                   expect_lock=False)
    # B 稳定 5 帧 —— 注意每帧必须是新对象，detect_paper 本来就是每帧新建
    ok &= run_case("B 稳定 5 帧锁定",
                   [frame() for _ in range(40)], expect_lock=True)
    # C 角点在跳：每帧偏移 5px，永远凑不满连续 5 帧
    jitter = [frame(shift=(5 * (i % 2), 0)) for i in range(200)]
    ok &= run_case("C 角点跳变打断计数", jitter, expect_lock=False)
    # D 重投影 5mm（阈值 3mm）不算
    ok &= run_case("D 重投影过大不算", [frame(reproj=5.0)] * 200, expect_lock=False)
    # E 一直没纸，必须超时返回而不是卡死
    ok &= run_case("E 没纸超时退出", [frame(have=False)] * 200, expect_lock=False)

    print("\n结论:", "全部通过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())