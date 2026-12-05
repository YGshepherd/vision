"""看板子 /dev/ttyACM0 上收到的所有 $ 帧（$S 和 $K），确认按键模式。"""
import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.protocol import decode_k, decode_s, describe_s_flags

s = serial.Serial("/dev/ttyACM0", 115200, timeout=0.2)
time.sleep(0.3)
s.reset_input_buffer()

buf = b""
end = time.time() + 3.0
while time.time() < end:
    d = s.read(512)
    if d:
        buf += d
s.close()

k_count = 0
s_count = 0
last_k = None
last_s = None
for line in buf.decode("utf-8", "replace").splitlines():
    line = line.strip()
    if not line.startswith("$"):
        continue
    if line.startswith("$K"):
        k_count += 1
        f = decode_k(line)
        if f:
            last_k = f
    elif line.startswith("$S"):
        s_count += 1
        f = decode_s(line)
        if f:
            last_s = f

print("3 秒内: $S %d 帧, $K %d 帧" % (s_count, k_count))
if last_s:
    print("$S: seq=%s flags=0x%02X (%s) rx_ok=%s last_g_seq=%s"
          % (last_s["seq"], last_s["flags"], describe_s_flags(last_s["flags"]),
             last_s.get("rx_ok"), last_s.get("last_g_seq")))
if last_k:
    print("$K: mode=%d A=%s T=%s R=%s complete=%s seq=%s"
          % (last_k["mode"], last_k.get("a_mm"), last_k.get("t_ms"),
             last_k.get("r_mm"), last_k.get("complete"), last_k.get("seq")))
    names = {0: "未选", 1: "打靶", 2: "正弦", 3: "画圆", 4: "循迹"}
    print("=> 当前按键模式: %s（%d）" % (names.get(last_k["mode"], "?"), last_k["mode"]))
else:
    print("没收到 $K —— 下位机可能没实现，或者按键没按过")