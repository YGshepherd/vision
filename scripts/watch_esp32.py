"""看 ESP32-S3 中转板的实时日志（不用开 IDF monitor）。

    run.cmd scripts\\watch_esp32.py                 # 默认 COM8
    run.cmd scripts\\watch_esp32.py --port COM5

只把关键行挑出来打印：bridge 的统计、UDP、WiFi。其它启动噪声过滤掉，
免得刷屏。按 Ctrl+C 退出。

联调时开两个窗口：
    窗口1  run.cmd scripts\\watch_esp32.py
    窗口2  run.cmd scripts\\run_mission.py --mode target --net 192.168.4.1

窗口1 里 "$G 计数" 和 "转发STM32" 跟着涨，就说明电脑→板子→STM32 通了。
"""
from __future__ import annotations

import argparse
import sys
import time

import serial

KEYS = ("bridge", "esp_netif", "wifi:mode", "dhcps", "rst:")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM8")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--all", action="store_true", help="不过滤，打印所有行")
    args = ap.parse_args()

    try:
        ser = serial.Serial(args.port, args.baud, timeout=0.2)
    except Exception as exc:
        print("打不开 %s：%s" % (args.port, exc))
        print("板子被其它程序占着？先关掉 idf.py monitor / 串口助手")
        return 1

    print("监听 %s @%d，Ctrl+C 退出" % (args.port, args.baud))
    print("-" * 60)
    buf = b""
    try:
        while True:
            buf += ser.read(4096)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "ignore").rstrip("\r")
                if not line:
                    continue
                if args.all or any(k in line for k in KEYS):
                    print("%s %s" % (time.strftime("%H:%M:%S"), line))
    except KeyboardInterrupt:
        pass
    finally:
        ser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())