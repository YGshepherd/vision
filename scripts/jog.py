"""手动把激光钉在一个角度上：验方向、验激光、看会不会堵转。

联调第 4 步用的就是它——一次只动一件事，比直接跑整条轨迹安全得多：

    # 1) 先只验方向，激光不亮，给 3°
    ./run.sh scripts/jog.py --serial /dev/ttyUSB0 --yaw 3 --no-laser

    # 2) 方向对了再点亮，看光斑落在纸面哪一块
    ./run.sh scripts/jog.py --serial /dev/ttyUSB0 --yaw 3 --pitch 3

    # 3) 四个角走一圈，检查有没有"某根轴反了"或两轴耦合
    ./run.sh scripts/jog.py --serial /dev/ttyUSB0 --square 4

**正负方向取决于云台装配和零点定义**，第一次务必给 2~3° 这种小角度，
看清往哪边转再加。急停开关放手边，Ctrl-C 会立刻关激光。

帧格式见 docs/视觉-下位机对接.md 第 3 节，发出的是和正式比赛完全一样的 `$G`。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vision import gcode, protocol                           # noqa: E402

# 同一角度连发这么多次，超过下位机 100 ms 超时它就会停转——所以必须持续发
DEFAULT_RATE = 100.0
TAIL_S = 0.25          # 每个点收尾时保持位置但激光灭，确保光斑不在移动中拖线
PANIC_S = 0.30         # 出事后补发的"激光灭"帧时长


class StatusReader(threading.Thread):
    """后台收 `$S`，把下位机回的**实测编码器角**留着。

    这是判断"电机到底动没动"最直接的证据：指令在变、实测不动，就是电机侧的问题。
    收发互不干扰，同一个串口上开线程读就行。
    """

    def __init__(self, ser) -> None:
        super().__init__(daemon=True)
        self.ser = ser
        self.stop = threading.Event()
        self.last = None            # 最近一条 $S
        self.count = 0
        self._buf = b""

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                n = self.ser.in_waiting
                data = self.ser.read(n if n else 1)
            except Exception:
                return
            if not data:
                time.sleep(0.01)
                continue
            self._buf += data
            while b"\n" in self._buf:
                raw, self._buf = self._buf.split(b"\n", 1)
                text = raw.decode("ascii", "ignore").strip()
                if text.startswith("$S"):
                    got = protocol.decode_s(text)
                    if got is not None:
                        self.last = got
                        self.count += 1

    def actual_text(self) -> str:
        if self.last is None:
            return "实测 ？(没收到 $S)"
        return "实测 yaw %+.2f°  pitch %+.2f°" % (self.last["yaw"],
                                                  self.last["pitch"])


def send_for(sink, seq: int, yaw: float, pitch: float, laser: bool,
             seconds: float, rate: float):
    """按固定频率连续发同一组角度，返回 (下一个 seq, 帧数, 迟到帧数)。

    必须连续发：下位机 100 ms 收不到 `$G` 就停转+关激光，
    所以"给一次角度就不管了"是行不通的。
    """
    period = 1.0 / max(1.0, rate)
    nxt = time.perf_counter()
    t_end = nxt + seconds
    frames = late = 0
    while time.perf_counter() < t_end:
        nxt += period
        wait = nxt - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        else:
            late += 1
        sink.send(seq, gcode.MODE_TARGET, yaw, pitch, laser)
        if sink.drain:                 # loop:// 干跑：不读空会写满 4 KB 缓冲
            sink.drain_read()
        seq = (seq + 1) & 0xFFFF
        frames += 1
    return seq, frames, late


def aim_point(sink, seq: int, yaw: float, pitch: float, args):
    """一个点：先不亮激光跑到位，再点亮，最后熄灭保持。"""
    seq, n1, l1 = send_for(sink, seq, yaw, pitch, False, args.settle, args.rate)
    seq, n2, l2 = send_for(sink, seq, yaw, pitch, not args.no_laser,
                           args.hold, args.rate)
    seq, n3, l3 = send_for(sink, seq, yaw, pitch, False, TAIL_S, args.rate)
    return seq, n1 + n2 + n3, l1 + l2 + l3


def laser_off(sink, seq: int, yaw: float, pitch: float) -> int:
    """兜底：连发一小段激光灭的帧，别让光斑留在纸上。"""
    try:
        seq, _, _ = send_for(sink, seq, yaw, pitch, False, PANIC_S, DEFAULT_RATE)
    except Exception:
        pass
    return seq


def main() -> int:
    ap = argparse.ArgumentParser(description="手动打一个固定角度，验方向/激光")
    ap.add_argument("--serial", required=True, help="如 /dev/ttyUSB0 或 COM3")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--yaw", type=float, default=0.0, help="水平角，度（正负看装配）")
    ap.add_argument("--pitch", type=float, default=0.0, help="俯仰角，度")
    ap.add_argument("--hold", type=float, default=None,
                    help="点亮保持多少秒（默认单点 1.5，--square 时 0.6）")
    ap.add_argument("--settle", type=float, default=0.4,
                    help="到位前先不亮激光跑多久，默认 0.4 s")
    ap.add_argument("--no-laser", action="store_true", help="全程不点亮（只验方向）")
    ap.add_argument("--square", type=float, default=None, metavar="DEG",
                    help="走一圈四个角，参数是半边长（度），例如 4")
    ap.add_argument("--sweep", type=float, default=None, metavar="DEG",
                    help="来回扫：+DEG → -DEG → 0，重复 --cycles 次（看动没动最清楚）")
    ap.add_argument("--sweep-axis", default="pitch", choices=["pitch", "yaw"],
                    help="扫哪个轴，默认 pitch")
    ap.add_argument("--cycles", type=int, default=3, help="--sweep 重复几轮")
    ap.add_argument("--no-watch", action="store_true",
                    help="不读回 $S（默认会读，用来显示实测角度）")
    ap.add_argument("--rate", type=float, default=DEFAULT_RATE, help="下发频率 Hz")
    ap.add_argument("--delay", type=float, default=2.0, help="开始前倒计时秒数")
    args = ap.parse_args()

    if args.hold is None:
        args.hold = 0.6 if (args.square or args.sweep) else 1.5

    # 点位：走一圈的顺序和赛题一致（左下 → 右下 → 右上 → 左上）
    if args.sweep:
        a = abs(args.sweep)
        points = []
        for _ in range(max(1, args.cycles)):
            for v in (a, -a, 0.0):
                points.append((v, 0.0) if args.sweep_axis == "yaw"
                              else (0.0, v))
    elif args.square:
        s = abs(args.square)
        points = [(-s, -s), (s, -s), (s, s), (-s, s)]
    else:
        points = [(args.yaw, args.pitch)]

    biggest = max(max(abs(y), abs(p)) for y, p in points)
    if biggest > 15.0:
        print("⚠ 角度 %.1f° 偏大：A4 纸在常见机位下横向也就 ±15° 左右，"
              "先确认云台行程和纸面范围" % biggest)

    try:
        import serial
    except ImportError:
        print("缺 pyserial：pip install pyserial")
        return 1

    try:
        if "://" in args.serial:            # loop:// 之类，不接硬件也能跑通流程
            ser = serial.serial_for_url(args.serial, args.baud,
                                        timeout=0, write_timeout=0.02)
        else:
            ser = serial.Serial(args.serial, args.baud,
                                timeout=0, write_timeout=0.02)
    except Exception as exc:
        print("串口打不开：%s: %s" % (type(exc).__name__, exc))
        print("→ ls /dev/ttyUSB*；Linux 还要在 dialout 组")
        return 1

    sink = gcode.SerialSink(args.serial, args.baud, ser=ser)
    sink.open()
    sink.drain = "://" in args.serial      # 虚拟口干跑，见 SerialSink.drain

    reader = None
    if not args.no_watch:
        reader = StatusReader(ser)
        reader.start()

    print("串口 %s @%d，模式 %s，%.0f Hz"
          % (args.serial, args.baud, "只验方向（激光灭）" if args.no_laser
             else "激光会点亮", args.rate))
    for y, p in points:
        print("  目标 yaw=%+.2f°  pitch=%+.2f°" % (y, p))
    print("  每个点：不亮激光跑 %.1f s → %s %.1f s → 熄灭保持 %.2f s"
          % (args.settle, "保持" if args.no_laser else "点亮",
             args.hold, TAIL_S))
    print("  急停放手边；Ctrl-C 立即关激光。")
    if reader is not None:
        print("  每个点结束后会打印下位机回的**实测**角度——指令在变而实测不动，"
              "就是电机没执行。")

    for i in range(int(args.delay)):
        print("  %d…" % (args.delay - i))
        time.sleep(1.0)
    if args.delay % 1.0:
        time.sleep(args.delay % 1.0)

    seq = 0
    total = late = 0
    last = points[-1]
    try:
        for y, p in points:
            print("→ yaw=%+.2f° pitch=%+.2f°" % (y, p))
            seq, n, l = aim_point(sink, seq, y, p, args)
            total += n
            late += l
            last = (y, p)
            if reader is not None:
                print("   %s（目标 yaw %+.2f° pitch %+.2f°）"
                      % (reader.actual_text(), y, p))
            if not sink.ok:
                print("✗ 发送失败：%s" % (sink.error or "串口断开"))
                break
    except KeyboardInterrupt:
        print("\n中断，关激光…")
    finally:
        if reader is not None:
            reader.stop.set()
            reader.join(timeout=0.3)
        laser_off(sink, seq, last[0], last[1])
        sink.close()

    print("-" * 62)
    print("共发 %d 帧，迟到 %d，串口状态 %s"
          % (sink.sent, late, "正常" if sink.ok else "故障：" + (sink.error or "?")))
    print("看完记得确认：光斑落点是否朝预期的方向偏、有没有抖动或异响")

    return 0 if sink.ok else 1


if __name__ == "__main__":
    sys.exit(main())