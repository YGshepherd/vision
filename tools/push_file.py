"""通过调试串口把本地文件推到板子上（base64 + heredoc，不需要 U 盘）。

板子现在没有网络，U 盘插拔又麻烦，改一行代码就得整个工程重传。
这个工具把文件转成 base64，用多行 heredoc 写进 /tmp/push.b64，
再在板子上 `base64 -d` 还原，最后用 md5 校验，传输错了会立刻发现。

用法：

    python tools/push_file.py vision/paper.py /opt/vision/vision/paper.py
    python tools/push_file.py config/board.json /opt/vision/config/board.json
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def find_port(explicit=None, timeout_s=8.0):
    if explicit:
        return explicit
    from serial.tools import list_ports
    deadline = time.time() + timeout_s
    while True:
        for p in list_ports.comports():
            hwid = (p.hwid or "").upper()
            if "VID:PID=1A86:7523" in hwid or "CH340" in (p.description or "").upper():
                return p.device
        if time.time() >= deadline:
            return None
        time.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser(description="串口推文件到板子")
    ap.add_argument("local")
    ap.add_argument("remote")
    ap.add_argument("--port", default=None)
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args()

    import serial

    with open(args.local, "rb") as f:
        data = f.read()
    md5 = hashlib.md5(data).hexdigest()
    b64 = base64.b64encode(data).decode("ascii")
    lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]

    port = find_port(args.port)
    if port is None:
        print("找不到 CH340 串口")
        return 1

    s = serial.Serial(port, 115200, timeout=0.3)
    time.sleep(0.3)
    s.reset_input_buffer()

    print("推送 %s（%d 字节，%d 行 base64）→ %s，经 %s"
          % (args.local, len(data), len(lines), args.remote, port))

    def send(text: str):
        s.write(text.encode("utf-8") + b"\n")
        time.sleep(0.008)

    send("cat > /tmp/push.b64 <<'PUSH_EOF'")
    for line in lines:
        send(line)
    send("PUSH_EOF")
    time.sleep(0.5)

    send("base64 -d /tmp/push.b64 > %s && md5sum %s && wc -c %s"
         % (args.remote, args.remote, args.remote))

    buf = b""
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        n = s.in_waiting
        if n:
            buf += s.read(n)
        else:
            time.sleep(0.05)
        if md5.encode() in buf:
            break
    s.close()

    text = buf.decode("utf-8", "replace")
    if md5 in text:
        print("✓ MD5 校验通过：%s" % md5)
        return 0
    print("✗ 校验失败，板子返回：")
    print(text[-400:])
    return 2


if __name__ == "__main__":
    sys.exit(main())