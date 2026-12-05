#!/usr/bin/env python3
"""开机自启的任务调度器：一直等车上的按键帧 `$K`，收到就执行对应任务。

为什么需要它
------------
赛题要求「模式由车上按键切换」，而按键在 F407（下位机）、视觉在 DR1（上位机）。
比赛时车上不能放电脑，所以上位机必须**开机自动就绪**，等按键来决定跑什么。

工作方式
--------
1. 等 `/dev/ttyACM0` 出现（ESP32 桥可能要枚举几秒）
2. 打开串口，一直读；`$S` 忽略，`$K` 里 `complete=1` 的就是"操作员按完了"
3. 关串口（run_mission 要独占它），起子进程跑 `run_mission.py`
4. 跑完回到第 2 步，继续等下一次按键

兜底
----
`--default-mode` 给了的话，开机 `--key-timeout` 秒内没等到按键就按这个模式跑一次。
这样即使 F407 还是旧固件（不发 `$K`），也能开机自动打靶；等固件更新后会自动
走按键流程，不用改这里。

日志走 stdout，由 init 脚本重定向到 /var/log/vision.log。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.protocol import decode_k

MODE_NAMES = {1: "打靶", 2: "正弦", 3: "画圆", 4: "循迹", 0: "未选"}

TARGET = "target"
SINE = "sine"
CIRCLE = "circle"


def log(msg: str) -> None:
    print("[%s] %s" % (time.strftime("%m-%d %H:%M:%S"), msg), flush=True)


def wait_serial(path: str, timeout_s: float = 60.0) -> bool:
    """等串口设备出现（开机时 ESP32 还没枚举完）。"""
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if os.path.exists(path):
            # 再等半秒，避免刚出现就被占
            time.sleep(0.5)
            return True
        time.sleep(0.5)
    return False


def key_to_args(k: dict) -> list[str] | None:
    """把一帧 `$K` 翻译成 run_mission.py 的命令行参数。

    参数超出赛题范围时按边界裁剪（run_mission 自己也会裁，这里先裁一次好打日志）。
    """
    mode = k.get("mode", 0)
    if mode == 1:
        return ["--mode", TARGET]
    if mode == 2:
        a = min(30, max(10, int(k.get("a_mm") or 20)))
        t = min(2000, max(1000, int(k.get("t_ms") or 1500)))
        return ["--mode", SINE, "--amplitude", str(a),
                "--period", "%.2f" % (t / 1000.0)]
    if mode == 3:
        r = min(80, max(30, int(k.get("r_mm") or 50)))
        return ["--mode", CIRCLE, "--radius", str(r)]
    if mode == 4:
        return None          # 循迹：视觉不参与
    return None


def default_args(mode_name: str) -> list[str] | None:
    if mode_name == TARGET:
        return ["--mode", TARGET]
    if mode_name == SINE:
        return ["--mode", SINE]
    if mode_name == CIRCLE:
        return ["--mode", CIRCLE]
    return None


def read_key(ser, timeout_s: float):
    """读串口直到拿到一帧 complete 的 `$K`；超时返回 None。"""
    buf = b""
    t0 = time.time()
    while True:
        if timeout_s > 0 and time.time() - t0 > timeout_s:
            return None
        try:
            data = ser.read(256)
        except Exception as exc:                 # 串口掉了（ESP32 掉线）
            log("串口读失败：%s: %s" % (type(exc).__name__, exc))
            return None
        if not data:
            continue
        buf += data
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            text = raw.decode("ascii", "ignore").strip()
            if not text.startswith("$K"):
                continue
            k = decode_k(text)
            if k is None:
                continue
            log("按键：模式=%s complete=%s A=%s T=%s R=%s"
                % (MODE_NAMES.get(k.get("mode"), "?"), k.get("complete"),
                   k.get("a_mm"), k.get("t_ms"), k.get("r_mm")))
            if k.get("complete"):
                return k


def run_mission(extra: list[str], args) -> int:
    cmd = [sys.executable, os.path.join(args.root, "scripts", "run_mission.py"),
           "--detect", "--auto", "--no-show",
           "--serial", args.serial,
           "--config", args.config,
           "--travel", str(args.travel)] + extra
    log("执行：" + " ".join(cmd))
    t0 = time.time()
    try:
        rc = subprocess.call(cmd, cwd=args.root)
    except Exception as exc:
        log("启动失败：%s: %s" % (type(exc).__name__, exc))
        return 1
    log("任务结束，退出码 %d，用时 %.1f s" % (rc, time.time() - t0))
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description="等按键 → 跑任务")
    ap.add_argument("--serial", default="/dev/ttyACM0")
    ap.add_argument("--config", default="/opt/vision/config/board.json")
    ap.add_argument("--root", default="/opt/vision")
    ap.add_argument("--travel", type=float, default=0.45)
    ap.add_argument("--key-timeout", type=float, default=20.0,
                    help="开机多少秒没等到按键就按 --default-mode 跑（0=一直等）")
    ap.add_argument("--default-mode", default="",
                    choices=["", TARGET, SINE, CIRCLE],
                    help="兜底模式：没等到按键时跑什么")
    args = ap.parse_args()

    log("调度器启动：serial=%s config=%s default=%s"
        % (args.serial, args.config, args.default_mode or "无"))
    if not wait_serial(args.serial):
        log("等不到 %s，检查 ESP32 是否插好" % args.serial)
        return 1

    first_round = True
    while True:
        timeout = args.key_timeout if (first_round and args.default_mode) else 0
        if not wait_serial(args.serial):
            time.sleep(2.0)
            continue
        try:
            ser = serial.Serial(args.serial, 115200, timeout=0.5)
        except Exception as exc:
            log("打不开 %s：%s（2 秒后重试）" % (args.serial, exc))
            time.sleep(2.0)
            continue

        k = read_key(ser, timeout)
        ser.close()

        if k is None:
            if first_round and args.default_mode:
                log("%.0f 秒内没等到按键，按兜底模式 %s 执行"
                    % (args.key_timeout, args.default_mode))
                first_round = False
                extra = default_args(args.default_mode)
                if extra:
                    run_mission(extra, args)
                continue
            # 串口可能掉了，稍等重开
            time.sleep(1.0)
            continue

        first_round = False
        extra = key_to_args(k)
        if extra is None:
            log("该模式视觉不参与，继续等")
            continue
        run_mission(extra, args)


if __name__ == "__main__":
    sys.exit(main())