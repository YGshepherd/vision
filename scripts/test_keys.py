"""车上按键（`$K` 帧）的解析与选参测试 —— 不接硬件。

赛题要求模式必须由车上按键切换，裁判给的 A/T/R 也从键盘输入。
按键在 F407、参数要进香橙派，中间就是一行 `$K`。这里把三条线拆开测：

    A 编解码往返          —— 帧格式两边对得上
    B 坏帧必须丢          —— 校验错/字段数不对
    C 只认「完整」的那帧   —— 输入过程中的半成品不能触发开跑
    D 参数越界要夹住       —— 10~30mm / 1.0~2.0s / 3~8cm
    E 循迹模式视觉待机     —— mode=4 不能去编译轨迹
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from vision import protocol                              # noqa: E402
from run_mission import apply_key_frame, key_text_lines, wait_key_frame  # noqa: E402

_fail = 0


def check(cond, name, detail=""):
    global _fail
    if not cond:
        _fail += 1
    print("  [%s] %-34s %s" % ("PASS" if cond else "FAIL", name, detail))


class FakeSerial:
    """喂一段字节流，模拟 F407 周期性发来的 `$K`。"""

    def __init__(self, data: bytes):
        self.buf = bytearray(data)

    @property
    def in_waiting(self):
        return len(self.buf)

    def read(self, n):
        n = min(n, len(self.buf))
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


def main() -> int:
    print("车上按键 $K 帧")

    # ---------- A 编解码往返 ----------
    for mode, a, t, r in ((1, 0, 0, 0), (2, 25, 1500, 0), (3, 0, 0, 50), (4, 0, 0, 0)):
        raw = protocol.encode_k(7, mode, a, t, r, complete=True)
        k = protocol.decode_k(raw.decode().strip())
        ok = (k is not None and k["mode"] == mode and k["a_mm"] == a
              and k["t_ms"] == t and k["r_mm"] == r and k["complete"])
        check(ok, "往返 mode=%d" % mode, raw.decode().strip())

    # ---------- B 坏帧 ----------
    good = protocol.encode_k(9, 2, 25, 1500, 0, complete=True).decode().strip()
    bad_cks = good[:-6] + "*00" + "\r\n"
    check(protocol.decode_k(bad_cks) is None, "校验错被丢")
    check(protocol.decode_k("$K,1,2,25*XX") is None, "字段数不对被丢")
    check(protocol.decode_k("$V,1,4,7,a,RED,1,2,3,4,5,6,7,8,1*00") is None, "不是 $K 的帧被丢")

    # ---------- B2 交叉验证：C 侧 keypad.c 实际打出来的帧 ----------
    # 这几条是 firmware/test_keypad.c 跑出来的原文，直接用 Python 解析，
    # 确认两边拼帧/拆帧的格式真的是同一套（不是各写各的）。
    c_frames = [
        ("$K,1,1,0,0,0,0*4B", dict(mode=1, a_mm=0, t_ms=0, r_mm=0, complete=False)),
        ("$K,2,1,0,0,0,1*49", dict(mode=1, a_mm=0, t_ms=0, r_mm=0, complete=True)),
        ("$K,3,2,25,0,0,0*7D", dict(mode=2, a_mm=25, t_ms=0, r_mm=0, complete=False)),
        ("$K,5,2,25,1500,0,0*4F", dict(mode=2, a_mm=25, t_ms=1500, r_mm=0, complete=False)),
        ("$K,6,2,25,1500,0,1*4D", dict(mode=2, a_mm=25, t_ms=1500, r_mm=0, complete=True)),
        ("$K,4,3,0,0,50,1*78", dict(mode=3, a_mm=0, t_ms=0, r_mm=50, complete=True)),
    ]
    bad = []
    for text, want in c_frames:
        k = protocol.decode_k(text)
        if k is None:
            bad.append(text + " 解析失败")
            continue
        for key, val in want.items():
            if k[key] != val:
                bad.append("%s: %s 应为 %s" % (text, key, val))
    check(not bad, "C 侧打出的帧 Python 认", "; ".join(bad[:2]))

    # ---------- C 只认完整帧 ----------
    stream = b"".join([
        protocol.encode_k(1, 2, 25, 0, 0, complete=False),        # 正在输 A
        b"garbage not a frame\r\n",
        protocol.encode_k(2, 2, 25, 0, 0, complete=False),        # 还是半成品
        bad_cks.encode(),
        protocol.encode_k(3, 2, 25, 1500, 0, complete=True),      # 完整
    ])
    k = wait_key_frame(FakeSerial(stream), view=None, timeout_s=2.0, log=lambda *_: None)
    check(k is not None and k["seq"] == 3 and k["t_ms"] == 1500, "跳过半成品/垃圾，拿到完整帧")

    # ---------- D 套参数 ----------
    args = argparse.Namespace(mode="circle", amplitude=20.0, period=1.5, radius=50.0)
    apply_key_frame(args, {"mode": 2, "a_mm": 25, "t_ms": 1500, "r_mm": 0})
    check(args.mode == "sine" and args.amplitude == 25.0 and args.period == 1.5,
          "正弦参数套上", "A=%.0f T=%.1f" % (args.amplitude, args.period))

    args2 = argparse.Namespace(mode="circle", amplitude=20.0, period=1.5, radius=50.0)
    apply_key_frame(args2, {"mode": 2, "a_mm": 99, "t_ms": 99, "r_mm": 0})
    check(args2.amplitude == 30.0 and args2.period == 1.0, "越界夹到边界",
          "A=%.0f T=%.1f" % (args2.amplitude, args2.period))

    args3 = argparse.Namespace(mode="target", amplitude=20.0, period=1.5, radius=50.0)
    apply_key_frame(args3, {"mode": 3, "a_mm": 0, "t_ms": 0, "r_mm": 50})
    check(args3.mode == "circle" and args3.radius == 50.0, "画圆参数套上")

    # ---------- E 循迹 ----------
    args4 = argparse.Namespace(mode="target", amplitude=20.0, period=1.5, radius=50.0)
    apply_key_frame(args4, {"mode": 4, "a_mm": 0, "t_ms": 0, "r_mm": 0})
    check(args4.mode == "track", "循迹模式不编译轨迹")

    # ---------- 屏幕文案 ----------
    lines = key_text_lines({"mode": 2, "a_mm": 25, "t_ms": 1500, "r_mm": 0, "complete": True})
    check("正弦" in lines[0] and "按 * 开始" in lines[-1], "屏幕文案", " / ".join(lines))
    lines = key_text_lines(None)
    check("等待按键" in lines[0], "没按键时的提示")

    print("\n结论:", "全部通过" if _fail == 0 else "有 %d 项失败" % _fail)
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())