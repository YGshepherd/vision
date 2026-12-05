"""短接 USB-TTL 的 TX/RX，用回环测出 CH340 的真实波特率。

原理：发 N 个字节，测收齐 N 个字节要多久。
    实际波特率 ≈ N * 10 bit / 耗时（8N1 每字节 10 bit）
回环不受"设置值"影响——写进去和读出来用的是同一个硬件速率，
所以测出来的是 CH340 真正跑的那个速率。

用法：先短接模块的 TXD/RXD，再跑本脚本。
"""
import time

import serial

REQ = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]
N = 2000                      # 每次发的字节数
PAYLOAD = bytes(range(256)) * (N // 256 + 1)
PAYLOAD = PAYLOAD[:N]

print("=== 回环测速率（TX/RX 必须短接）===")
for req in REQ:
    try:
        s = serial.Serial("/dev/ttyUSB0", req, timeout=2)
    except Exception as e:
        print("%-7d OPEN FAIL %s" % (req, e))
        continue

    s.reset_input_buffer()
    t0 = time.time()
    try:
        s.write(PAYLOAD)
        s.flush()
        got = b""
        while len(got) < N and time.time() - t0 < 3:
            got += s.read(N - len(got))
    except Exception as e:
        print("%-7d 写入失败 %s" % (req, e))
        s.close()
        continue
    dt = time.time() - t0
    s.close()

    if dt <= 0 or len(got) == 0:
        print("%-7d 收到 0 字节" % req)
        continue

    actual = len(got) * 10.0 / dt
    match = "内容一致" if got == PAYLOAD[:len(got)] else "内容不符"
    print("请求 %-7d 收 %4d 字节  耗时 %.3f s  => 实际约 %7.0f bps  %s"
          % (req, len(got), dt, actual, match))
print("=== 完 ===")