"""扫一遍波特率，找哪个请求值能让 CH340 实际跑在 115200（能读出 $S 的那档）。"""
import time

import serial

rates = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 76800, 115200,
         128000, 230400, 250000, 256000, 460800, 500000, 921600]

for baud in rates:
    try:
        s = serial.Serial("/dev/ttyUSB0", baud, timeout=0.5)
    except Exception as e:
        print("%-7d OPEN FAIL %s" % (baud, e))
        continue
    buf = b""
    end = time.time() + 1.2
    while time.time() < end:
        try:
            d = s.read(512)
        except Exception:
            break
        if d:
            buf += d
    s.close()
    has_s = b"$S" in buf
    printable = sum(1 for c in buf if 32 <= c < 127)
    ratio = (printable / len(buf)) if buf else 0.0
    print("%-7d %4d bytes  可打印 %4.0f%%  %s %s"
          % (baud, len(buf), ratio * 100,
             "<= $S OK" if has_s else "",
             repr(buf[:48])))