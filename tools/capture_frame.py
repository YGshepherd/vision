"""从 DR1 板子抓一帧，传回电脑存成 JPEG（走串口，不需要网络/U盘）。

原理：板子上用 OpenCV 抓一帧 → 编码成 JPEG → base64 打到串口 → 这里解码存盘。
640×480 的 JPEG 大约 40~60 KB，base64 后 55~80 KB，115200 下约 7 秒。

用法：

    python tools/capture_frame.py
    python tools/capture_frame.py --index 0 --out out/x.jpg
    python tools/capture_frame.py --width 1280 --height 720

注意：板子的串口终端一次只能被一个程序占用，运行前关掉 VOFA+ / SecureCRT。
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 在板子上执行的 Python 脚本（单行，避免跨行带来的引号问题）
#
# 标记拼出来而不是写字面量：板子的 shell 会把命令原样回显一遍，
# 字面量标记会出现在回显里，解析时就会把自己的回显当成输出。
REMOTE_SCRIPT = r'''
import cv2,base64,sys
s="B64"+"BEGIN";e="B64"+"END"
c=cv2.VideoCapture({index})
c.set(3,{width});c.set(4,{height})
ok=False;f=None
for i in range(10):
    ok,f=c.read()
    if ok: break
    import time;time.sleep(0.1)
sys.stdout.write("\n"+s+"\n")
if ok:
    sys.stdout.write(base64.b64encode(cv2.imencode(".jpg",f)[1].tobytes()).decode()+"\n")
else:
    sys.stdout.write("CAPTURE_FAILED\n")
sys.stdout.write(e+"\n")
'''


def find_port(explicit: str | None, timeout_s: float = 10.0) -> str | None:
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
    ap = argparse.ArgumentParser(description="从板子抓一帧传回电脑")
    ap.add_argument("--port", default=None)
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "board_frame.jpg"))
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args()

    import serial

    port = find_port(args.port)
    if port is None:
        print("找不到 CH340 串口")
        return 1

    script = REMOTE_SCRIPT.format(index=args.index, width=args.width,
                                  height=args.height)
    # 用 heredoc 把脚本喂给 python3，避免 -c 的引号地狱
    cmd = "python3 - <<'PYEOF'\n" + script.strip() + "\nPYEOF\n"

    s = serial.Serial(port, 115200, timeout=0.3)
    time.sleep(0.3)
    s.reset_input_buffer()
    print("串口 %s，抓帧中（%dx%d）…" % (port, args.width, args.height))

    for line in cmd.splitlines():
        s.write(line.encode() + b"\n")
        time.sleep(0.05)

    buf = b""
    deadline = time.time() + args.timeout
    b64 = []
    in_block = False
    while time.time() < deadline:
        n = s.in_waiting
        if n:
            buf += s.read(n)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                text = raw.decode("ascii", "ignore").strip()
                if text.endswith("B64BEGIN"):
                    in_block = True
                    b64 = []
                    continue
                if text.endswith("B64END"):
                    in_block = False
                    if b64:
                        data = base64.b64decode("".join(b64))
                        os.makedirs(os.path.dirname(args.out), exist_ok=True)
                        with open(args.out, "wb") as f:
                            f.write(data)
                        print("已保存 %s（%d 字节）" % (args.out, len(data)))
                        s.close()
                        return 0
                    print("板子返回空数据")
                    s.close()
                    return 2
                if in_block:
                    if "CAPTURE_FAILED" in text:
                        print("板子抓帧失败（摄像头没打开？）")
                        s.close()
                        return 3
                    if text:
                        b64.append(text)
        else:
            time.sleep(0.05)

    print("超时，没收到完整数据（累计 %d 字节）" % len(buf))
    s.close()
    return 4


if __name__ == "__main__":
    sys.exit(main())