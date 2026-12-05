"""在 DR1 板子上验证 /dev/ttyACM0（ESP32 桥）：收 $S、发 $G。"""
import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.gcode import encode_g
from vision.protocol import decode_s, describe_s_flags

PORT = "/dev/ttyACM0"

try:
    s = serial.Serial(PORT, 115200, timeout=0.2)
except Exception as e:
    print("打不开 %s: %s" % (PORT, e))
    raise SystemExit(1)

print("打开 %s 成功" % PORT)
time.sleep(0.3)
s.reset_input_buffer()


def read_frames(sec=1.5):
    buf = b""
    end = time.time() + sec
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


frames = read_frames()
print("1.5 秒收到 %d 个 $S 帧" % len(frames))
if not frames:
    print("   → 收不到。检查 ESP32 的 GPIO18 是否接 F407 的 TX")
    raise SystemExit(2)

b = frames[-1]
print("   最新: seq=%s yaw=%.2f flags=0x%02X(%s) rx_ok=%s last_g_seq=%s"
      % (b["seq"], b["yaw"], b["flags"], describe_s_flags(b["flags"]),
         b.get("rx_ok"), b.get("last_g_seq")))

print("\n发 150 帧 $G (mode=1 打靶, yaw=15°)")
for i in range(150):
    s.write(encode_g(i, 1, 15.0, 0.0, False))
    time.sleep(0.01)
time.sleep(0.5)

after = read_frames(2.0)
if after:
    a = after[-1]
    print("发送后: seq=%s flags=0x%02X(%s) rx_ok=%s last_g_seq=%s"
          % (a["seq"], a["flags"], describe_s_flags(a["flags"]),
             a.get("rx_ok"), a.get("last_g_seq")))
    print()
    print("rx_ok:      %s -> %s" % (b.get("rx_ok"), a.get("rx_ok")))
    print("last_g_seq: %s -> %s" % (b.get("last_g_seq"), a.get("last_g_seq")))
    if (a.get("rx_ok") or 0) > (b.get("rx_ok") or 0):
        print("=> 板子与 F407 双向通信成功")
    else:
        print("=> 下行没通，检查 GPIO17 -> F407 RX")
else:
    print("发送后没收到 $S")

s.close()