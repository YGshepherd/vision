"""直接在电脑上测 F407：找哪个 CH340 在发 $S，然后发 $G 看有没有反应。

用来把「F407 的问题」和「ESP32 桥的问题」分开：
  - 如果电脑发的 $G 能让云台动 → F407 和它的 RX 都是好的，问题在 ESP32 那边
  - 如果电脑发也没反应 → F407 不认这个格式，或者 RX 引脚不对
"""
import sys
import time

sys.path.insert(0, r"C:\Users\Levi\Desktop\vision")

import serial
from serial.tools import list_ports

from vision.gcode import encode_g
from vision.protocol import decode_s, describe_s_flags

# ---- 1. 找在发 $S 的串口 ----
cands = []
for p in list_ports.comports():
    hwid = (p.hwid or "").upper()
    if "1A86:7523" in hwid or "CH340" in (p.description or "").upper():
        cands.append(p.device)

print("CH340 端口:", cands)
if not cands:
    print("没找到 CH340，USB-TTL 插好了吗？")
    raise SystemExit(1)

target = None
for dev in cands:
    try:
        s = serial.Serial(dev, 115200, timeout=0.2)
    except Exception as e:
        print("  %s 打不开（%s）" % (dev, e))
        continue
    time.sleep(0.3)
    s.reset_input_buffer()
    buf = b""
    end = time.time() + 1.5
    while time.time() < end:
        d = s.read(256)
        if d:
            buf += d
    s.close()
    print("  %s: %d 字节, 有 $S=%s" % (dev, len(buf), b"$S" in buf))
    if b"$S" in buf:
        target = dev
        break

if target is None:
    print("没有端口在发 $S —— F407 没上电，或者 RXD 没接对")
    raise SystemExit(2)

print("\n使用 %s 读 F407" % target)
s = serial.Serial(target, 115200, timeout=0.2)
time.sleep(0.3)
s.reset_input_buffer()


def read_status(seconds=1.5):
    buf = b""
    end = time.time() + seconds
    while time.time() < end:
        d = s.read(512)
        if d:
            buf += d
    out = []
    for line in buf.decode("utf-8", "replace").splitlines():
        f = decode_s(line.strip())
        if f:
            out.append(f)
    return out


before = read_status()
if before:
    b = before[-1]
    print("发送前: seq=%s yaw=%.2f flags=0x%02X (%s) rx_ok=%s last_g_seq=%s"
          % (b["seq"], b["yaw"], b["flags"], describe_s_flags(b["flags"]),
             b.get("rx_ok"), b.get("last_g_seq")))

print("\n发 150 帧 $G：mode=1(打靶) yaw=15°")
for i in range(150):
    s.write(encode_g(i, 1, 15.0, 0.0, False))
    time.sleep(0.01)
time.sleep(0.5)

after = read_status(2.0)
if after:
    a = after[-1]
    print("发送后: seq=%s yaw=%.2f flags=0x%02X (%s) rx_ok=%s last_g_seq=%s"
          % (a["seq"], a["yaw"], a["flags"], describe_s_flags(a["flags"]),
             a.get("rx_ok"), a.get("last_g_seq")))
    print()
    if before and a.get("last_g_seq") != before[-1].get("last_g_seq"):
        print("=> last_g_seq 变了：F407 收到了 $G ✓")
    elif abs(a["yaw"]) > 0.5:
        print("=> 回声 yaw=%.2f：F407 收到了 $G ✓" % a["yaw"])
    else:
        print("=> 没变化：F407 可能没收到，或固件不上报这两个字段")
        print("   看云台有没有转过去到 15 度")
s.close()