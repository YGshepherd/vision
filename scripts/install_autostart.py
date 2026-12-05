#!/usr/bin/env python3
"""在板子上安装/卸载开机自启（Buildroot 的 /etc/init.d/S99vision）。

用法（在板子上）：

    python3 scripts/install_autostart.py                 # 安装，默认参数
    python3 scripts/install_autostart.py --default-mode ""   # 只等按键，不兜底
    python3 scripts/install_autostart.py --remove        # 卸载

装完之后：

    /etc/init.d/S99vision start      # 手动启动
    /etc/init.d/S99vision stop
    /etc/init.d/S99vision status
    tail -f /var/log/vision.log      # 看运行日志
"""
from __future__ import annotations

import argparse
import os
import stat
import sys

INIT_PATH = "/etc/init.d/S99vision"

TEMPLATE = """#!/bin/sh
#
# S99vision —— 开机自启视觉任务调度器
#
# 由 scripts/install_autostart.py 生成，别手改；改参数请重跑那个脚本。
#
#   /etc/init.d/S99vision {{start|stop|restart|status}}
#   日志：{logfile}

DAEMON={daemon}
PIDFILE=/var/run/vision.pid
LOGFILE={logfile}
PY=/usr/bin/python3

start() {{
    if [ -f "$PIDFILE" ] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
        echo "vision: already running (pid $(cat $PIDFILE))"
        return 0
    fi
    echo "vision: starting"
    $PY "$DAEMON" \\
        --serial {serial} \\
        --config {config} \\
        --travel {travel} \\
        --key-timeout {key_timeout} \\
        --default-mode "{default_mode}" \\
        >> "$LOGFILE" 2>&1 &
    echo $! > "$PIDFILE"
    echo "vision: pid $!"
}}

stop() {{
    if [ -f "$PIDFILE" ]; then
        PID=$(cat "$PIDFILE")
        kill "$PID" 2>/dev/null
        rm -f "$PIDFILE"
        echo "vision: stopped (pid $PID)"
    else
        echo "vision: not running"
    fi
}}

status() {{
    if [ -f "$PIDFILE" ] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
        echo "vision: running (pid $(cat $PIDFILE))"
        echo "--- 最近日志 ---"
        tail -n 8 "$LOGFILE" 2>/dev/null
    else
        echo "vision: stopped"
    fi
}}

case "$1" in
    start)   start ;;
    stop)    stop ;;
    restart) stop; sleep 1; start ;;
    status)  status ;;
    *)       echo "Usage: $0 {{start|stop|restart|status}}"; exit 1 ;;
esac
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="安装/卸载开机自启")
    ap.add_argument("--daemon", default="/opt/vision/scripts/task_runner.py")
    ap.add_argument("--serial", default="/dev/ttyACM0")
    ap.add_argument("--config", default="/opt/vision/config/board.json")
    ap.add_argument("--travel", type=float, default=0.45)
    ap.add_argument("--key-timeout", type=float, default=20.0)
    ap.add_argument("--default-mode", default="target",
                    help="没等到按键就跑这个（target/sine/circle），空字符串=只等按键")
    ap.add_argument("--logfile", default="/var/log/vision.log")
    ap.add_argument("--remove", action="store_true", help="卸载自启")
    args = ap.parse_args()

    if args.remove:
        if os.path.exists(INIT_PATH):
            os.remove(INIT_PATH)
            print("已删除 %s" % INIT_PATH)
        else:
            print("%s 不存在" % INIT_PATH)
        return 0

    if not os.path.exists(args.daemon):
        print("[x] 找不到 %s，先把 task_runner.py 推上去" % args.daemon)
        return 1
    if not os.path.exists(args.config):
        print("[x] 找不到配置 %s" % args.config)
        return 1

    body = TEMPLATE.format(daemon=args.daemon, serial=args.serial,
                           config=args.config, travel=args.travel,
                           key_timeout=args.key_timeout,
                           default_mode=args.default_mode,
                           logfile=args.logfile)
    with open(INIT_PATH, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(INIT_PATH, os.stat(INIT_PATH).st_mode | stat.S_IXUSR
             | stat.S_IXGRP | stat.S_IXOTH)

    print("已安装 %s" % INIT_PATH)
    print("  守护脚本 : %s" % args.daemon)
    print("  串口     : %s" % args.serial)
    print("  配置     : %s" % args.config)
    print("  travel   : %.2f s" % args.travel)
    print("  兜底模式 : %s（%.0f 秒没等到按键就执行）"
          % (args.default_mode or "无，只等按键", args.key_timeout))
    print("  日志     : %s" % args.logfile)
    print()
    print("手动控制：")
    print("  /etc/init.d/S99vision start|stop|restart|status")
    print("  tail -f %s" % args.logfile)
    print()
    print("下次开机自动生效。现在想立刻启动就执行 start。")
    return 0


if __name__ == "__main__":
    sys.exit(main())