"""串口自测：把真实的 `$G` 帧发出去，同时把回来的东西收下来。

两种用法，对应 docs/视觉-下位机对接.md 第 7 节的第 2、3 步：

    ① 回环自测（USB-TTL 的 TX 和 RX 短接）
       run.cmd scripts\\test_serial.py --port COM8 --loopback
       期望：发出 = 收回，一帧不差。验的是"线、驱动、波特率"没问题。

    ② 接上下位机，看它会不会解析
       run.cmd scripts\\test_serial.py --port COM8
       期望：要么收到 `$S` 状态帧（能看到它解析成功的帧数），
             要么什么都没回（说明它只收不发，也算正常）。

帧不是随便造的，就是当天要发的那批——用仿真纸面跑一遍打靶轨迹，
所以顺带也验了"轨迹编译 → 帧编码"整条链路。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vision import gcode, mission, protocol               # noqa: E402
from vision.config import Config                          # noqa: E402
from vision.paper import synthetic_paper                  # noqa: E402
from vision.targeting import Mount, PaperTargeter         # noqa: E402


def build_frames(cfg, pattern: str, rate: float):
    """按真实轨迹编译出一串 (seq, mode, yaw, pitch, laser)。"""
    mount = Mount.from_fov(1280, 720, cfg.control.hfov_deg)
    targeter = PaperTargeter(synthetic_paper(), mount)
    plan = mission.make_plan(pattern, cfg.paper)
    comp = mission.compile_plan(plan, targeter, approach_s=0.4, rate_hz=rate)
    return [(int(round(t * 1000)), comp.mode, float(y), float(p), bool(l))
            for t, y, p, l in zip(comp.t, comp.yaw, comp.pitch, comp.laser)]


class Reader(threading.Thread):
    """后台收串口：按行切开，统计有效帧和坏帧。"""

    def __init__(self, ser) -> None:
        super().__init__(daemon=True)
        self.ser = ser
        self.stop = threading.Event()
        self.lines = 0
        self.frames = 0
        self.bad = 0
        self.texts = []
        self.status = []          # 收到的 $S 状态帧，按顺序
        self.status_raw = []      # 对应的原文，出问题时好对照
        self._buf = b""

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                n = self.ser.in_waiting
                data = self.ser.read(n if n else 1)
            except Exception:
                return
            if not data:
                time.sleep(0.002)
                continue
            self._buf += data
            while b"\n" in self._buf:
                raw, self._buf = self._buf.split(b"\n", 1)
                text = raw.decode("ascii", "ignore").strip()
                if not text:
                    continue
                self.lines += 1
                if text.startswith("$"):
                    if gcode.decode_g(text) is not None:
                        self.frames += 1
                        self.texts.append(text)
                        continue
                    parsed = protocol.decode_s(text)
                    if parsed is not None:
                        self.status.append(parsed)
                        self.status_raw.append(text)
                        continue
                    self.bad += 1


def report_status(status, sent_count, raw=None):
    """把 `$S` 状态帧翻译成"下位机到底解析成功没有"。

    返回 True=正常 / False=对不上 / None=看不出来（没回传或只有 v1 格式）。
    raw 是收到的原文，对不上时打出来——字段顺序和文档不一致时一眼能看出来。
    """
    status = [s for s in (status or []) if s]      # 收线程里可能的 None 先滤掉
    if not status:
        print("· 没收到 $S —— 下位机未实现回传（只收不发也算正常）")
        return None

    first, last = status[0], status[-1]
    print("-" * 62)
    print("$S 状态帧 %d 条，格式 v%d" % (len(status), last["version"]))

    if last["version"] < 2:
        print("  v1 只回角度：yaw %.2f° pitch %.2f°"
              % (last["yaw"], last["pitch"]))
        print("  没有计数就判断不了解析结果，要让下位机按 v2 发（见对接文档 §5）")
        return None

    print("  rx_ok      %d → %d（+%d），rx_err %d → %d"
          % (first["rx_ok"], last["rx_ok"], last["rx_ok"] - first["rx_ok"],
             first["rx_err"], last["rx_err"]))
    print("  last_g_seq %d，flags 0x%02X（%s）"
          % (last["last_g_seq"], last["flags"],
             protocol.describe_s_flags(last["flags"])))
    print("  实测角     yaw %+.2f°  pitch %+.2f°"
          "（下位机编码器实测；指令一直在变而这里不动，就是电机没执行）"
          % (last["yaw"], last["pitch"]))

    if not sent_count:
        return None

    expect = (sent_count - 1) & 0xFFFF
    if last["last_g_seq"] == expect:
        print("  ✓ 一帧不丢：它解析到的最后一帧，正是我最后发出去的那一帧（seq=%d）" % expect)
        gap = sent_count - (last["rx_ok"] - first["rx_ok"])
        if gap > 0:
            print("    rx_ok 只涨了 %d 而不是 %d，差的 %d 帧是在首条 $S 到达之前就解析掉的——"
                  % (last["rx_ok"] - first["rx_ok"], sent_count, gap))
            print("    状态帧 10 Hz，两条之间有约 10 帧的盲区，不是丢帧。")
        return True

    print("  ✗ 对不上：我最后发的是 seq=%d，它最后解析到的是 %d"
          % (expect, last["last_g_seq"]))
    if last["rx_err"] > first["rx_err"]:
        print("    rx_err 在涨 → 收到了但校验/格式错，查校验和算法和 $ * \\n 格式")
    else:
        print("    rx_err 没涨 → 大概率根本没收到，查波特率、共地、TX/RX 是否交叉")
    if raw:
        print("    最近一帧原文：%s" % raw[-1])
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True, help="如 COM8 或 /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--rate", type=float, default=100.0, help="下发频率 Hz")
    ap.add_argument("--count", type=int, default=0, help="发多少帧，0=按轨迹全长")
    ap.add_argument("--pattern", default="target",
                    choices=["target", "sine", "circle"], help="用哪条轨迹当样本")
    ap.add_argument("--loopback", action="store_true",
                    help="TX-RX 短接自测：要求原样收回来")
    ap.add_argument("--timeout", type=float, default=0.6, help="发完后再等多久收尾巴")
    args = ap.parse_args()

    try:
        import serial
    except ImportError:
        print("缺 pyserial：pip install pyserial")
        return 1

    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    frames = build_frames(cfg, args.pattern, args.rate)
    if args.count:
        frames = frames[:args.count]

    try:
        if "://" in args.port:          # 支持 pyserial 的虚拟口，如 loop:// 做干跑
            ser = serial.serial_for_url(args.port, args.baud,
                                        timeout=0, write_timeout=0.2)
        else:
            ser = serial.Serial(args.port, args.baud, timeout=0, write_timeout=0.2)
    except Exception as exc:
        print("串口打不开：%s: %s" % (type(exc).__name__, exc))
        print("→ ls /dev/ttyUSB* 或查设备管理器；Linux 还要在 dialout 组")
        return 1

    print("串口 %s @%d，样本 %s 轨迹 %d 帧，按 %.0f Hz 发"
          % (args.port, args.baud, args.pattern, len(frames), args.rate))
    print("  期望：%s" % ("原样收回（回环）" if args.loopback else "下位机自己解析"))

    reader = Reader(ser)
    reader.start()

    sent = []
    period = 1.0 / max(1.0, args.rate)
    next_t = time.perf_counter()
    t0 = next_t
    late = 0
    try:
        for i, (_, mode, yaw, pitch, laser) in enumerate(frames):
            next_t += period
            now = time.perf_counter()
            wait = next_t - now
            if wait > 0:
                time.sleep(wait)
            else:
                late += 1
            frame = gcode.encode_g(i & 0xFFFF, mode, yaw, pitch, laser)
            try:
                ser.write(frame)
            except Exception as exc:            # 线被拔了之类
                print("\n写串口失败：%s: %s" % (type(exc).__name__, exc))
                break
            sent.append(frame.decode().strip())
    except KeyboardInterrupt:
        print("\n中断")
    elapsed = time.perf_counter() - t0

    time.sleep(args.timeout)          # 收尾巴
    reader.stop.set()
    reader.join(timeout=0.5)
    ser.close()

    print("-" * 62)
    print("发出 %d 帧 / %.2f s（实际 %.0f Hz，迟到 %d）"
          % (len(sent), elapsed, len(sent) / max(1e-6, elapsed), late))
    print("收到 %d 行：$G %d 帧，$S 状态 %d 条，坏帧 %d"
          % (reader.lines, reader.frames, len(reader.status), reader.bad))

    ok = True
    if args.loopback:
        if reader.frames != len(sent):
            print("✗ 回环丢帧：发 %d 收 %d" % (len(sent), reader.frames))
            ok = False
        else:
            diff = [i for i, (a, b) in enumerate(zip(sent, reader.texts)) if a != b]
            if diff:
                print("✗ 回环内容不一致，第一处在第 %d 帧：" % diff[0])
                print("   发: %s" % sent[diff[0]])
                print("   收: %s" % reader.texts[diff[0]])
                ok = False
            else:
                print("✓ 回环一致：%d 帧一帧不差" % len(sent))
    else:
        if reader.lines == 0:
            print("· 下位机没回任何字节（只收不发，正常）")
        else:
            if report_status(reader.status, len(sent), reader.status_raw) is False:
                ok = False
            if reader.frames:
                print("· 另外回了 %d 帧 $G（回显/转发）" % reader.frames)

    print("样例帧：%s" % sent[len(sent) // 2] if sent else "无")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())