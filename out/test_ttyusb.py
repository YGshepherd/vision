"""测 /dev/ttyUSB0 能不能收到 F407 的 $S 帧（验证 generic 驱动是否支持 CH340 的波特率）。"""
import time

import serial

try:
    s = serial.Serial("/dev/ttyUSB0", 115200, timeout=1)
    print("opened ok, baud =", s.baudrate)
except Exception as e:
    print("OPEN FAIL:", type(e).__name__, e)
    raise SystemExit(1)

buf = b""
end = time.time() + 4
while time.time() < end:
    try:
        d = s.read(256)
    except Exception as e:
        print("READ FAIL:", type(e).__name__, e)
        break
    if d:
        buf += d

s.close()
print("收到 %d 字节" % len(buf))
print(repr(buf[:300]))
if b"$S" in buf:
    print("=> 收到 $S，链路正常")
else:
    print("=> 没收到 $S（F407 没上电 / 波特率不对 / 驱动不支持）")