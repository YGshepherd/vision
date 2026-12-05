"""回环测 CH340 真实速率（TX/RX 必须短接）。只测几档，跑得快。"""
import time

import serial

N = 400
PAYLOAD = (b"ABCDEFGHIJ" * (N // 10 + 1))[:N]
REQ = [9600, 115200, 921600]

for req in REQ:
    try:
        s = serial.Serial("/dev/ttyUSB0", req, timeout=0.3)
    except Exception as e:
        print("req %-7d OPEN FAIL %s" % (req, e), flush=True)
        continue
    try:
        s.reset_input_buffer()
    except Exception:
        pass

    t0 = time.time()
    got = b""
    try:
        s.write(PAYLOAD)
        s.flush()
        while len(got) < N and time.time() - t0 < 1.5:
            got += s.read(N - len(got))
    except Exception as e:
        print("req %-7d 写失败 %s" % (req, e), flush=True)
        s.close()
        continue
    dt = time.time() - t0
    s.close()

    if not got:
        print("req %-7d 收 0 字节（短接了吗？）" % req, flush=True)
        continue
    rate = len(got) * 10.0 / max(dt, 1e-3)
    same = "内容一致" if got == PAYLOAD[:len(got)] else "内容不符"
    print("req %-7d 收 %3d 字节 耗时 %.3f s => 实际 %7.0f bps  %s"
          % (req, len(got), dt, rate, same), flush=True)

print("=== 完 ===", flush=True)