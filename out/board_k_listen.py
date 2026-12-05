import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.protocol import decode_k, decode_s

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0

out = open("/tmp/k_listen.log", "w")

try:
    s = serial.Serial("/dev/ttyACM0", 115200, timeout=0.3)
except Exception as e:
    out.write("打开失败: %s\n" % e)
    out.close()
    raise SystemExit(1)

out.write("开始监听 %s，时长 %.0f 秒\n" % (time.strftime("%H:%M:%S"), DUR))
out.flush()

buf = b""
k_count = 0
s_count = 0
end = time.time() + DUR
while time.time() < end:
    d = s.read(512)
    if not d:
        continue
    buf += d
    while b"\n" in buf:
        raw, buf = buf.split(b"\n", 1)
        text = raw.decode("ascii", "ignore").strip()
        if text.startswith("$K"):
            k_count += 1
            k = decode_k(text)
            out.write("K帧 %s\n  -> %s\n" % (text, k))
            out.flush()
        elif text.startswith("$S"):
            s_count += 1
            if s_count % 20 == 1:
                f = decode_s(text)
                out.write("S帧 seq=%s flags=0x%02X rx_ok=%s\n"
                          % (f["seq"] if f else "?",
                             f["flags"] if f else 0,
                             f.get("rx_ok") if f else "?"))
                out.flush()

s.close()
out.write("结束：$K %d 个，$S %d 个\n" % (k_count, s_count))
out.close()
print("done")