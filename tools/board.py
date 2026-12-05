"""和 DR1 板子的串口控制台说话（自动找 CH340，不用记 COM 号）。

板子的 DEBUG UART1 用的是 CH340（VID:PID = 1A86:7523），Windows 每次拔插
都会重新分配 COM 号（COM8 → COM7 → ...），所以这里按 VID:PID 找，不写死端口。

用法：

    python tools/board.py                        # 找端口、发个回车、看提示符
    python tools/board.py --cmd "ls /dev/sd*"    # 跑一条命令
    python tools/board.py --cmd "cat /proc/cpuinfo | head -5" --wait 2
    python tools/board.py --port COM9 --cmd ls   # 手动指定端口

注意：板子的串口终端**一次只能被一个程序占用**。运行前请关掉 VOFA+ /
SecureCRT 之类的工具，否则会报 PermissionError 或 "device not functioning"。
"""
from __future__ import annotations

import argparse
import sys
import time

CH340 = (0x1A86, 0x7523)


def find_port(explicit: str | None, timeout_s: float = 0.0) -> str | None:
    """找 CH340 的串口。timeout_s > 0 时轮询等待它出现。

    为什么会需要等：这根 USB 线接触不良时，设备会反复出现又消失
    （Windows 里表现为 COM 号来回变），等一会儿往往能抓到一次。
    """
    deadline = time.time() + max(0.0, timeout_s)
    while True:
        if explicit:
            return explicit
        try:
            from serial.tools import list_ports
        except ImportError:
            print("缺 pyserial：pip install pyserial")
            return None

        candidates = []
        for p in list_ports.comports():
            hwid = (p.hwid or "").upper()
            if "VID:PID=1A86:7523" in hwid or "CH340" in (p.description or "").upper():
                candidates.append(p.device)
        if candidates:
            return candidates[-1]
        if time.time() >= deadline:
            return None
        time.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser(description="DR1 板子串口客户端")
    ap.add_argument("--port", default=None, help="不指定则自动找 CH340")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--cmd", default=None, help="要执行的命令（多条用 ; 分隔）")
    ap.add_argument("--script-file", default=None,
                    help="把本地 .py 文件送到板子上用 python3 执行（heredoc）")
    ap.add_argument("--wait", type=float, default=1.2, help="命令后等多久收输出（秒）")
    ap.add_argument("--list", action="store_true", help="只列出串口")
    ap.add_argument("--wait-port", type=float, default=8.0,
                    help="等 CH340 出现最多多少秒（接触不良时会闪断）")
    args = ap.parse_args()

    try:
        import serial
        from serial.tools import list_ports
    except ImportError:
        print("缺 pyserial：pip install pyserial")
        return 1

    if args.list:
        for p in list_ports.comports():
            print("%-8s %-40s %s" % (p.device, p.description or "", p.hwid or ""))
        return 0

    port = find_port(args.port, args.wait_port)
    if port is None:
        print("没找到 CH340 串口。检查：")
        print("  1) DEBUG UART1 那根 USB 线插好了吗")
        print("  2) 板子通电了吗")
        print("  3) 设备管理器里有没有 USB-SERIAL CH340")
        print("\n当前所有串口：")
        for p in list_ports.comports():
            print("  %-8s %-30s %s" % (p.device, p.description or "", p.hwid or ""))
        return 1

    try:
        s = serial.Serial(port, args.baud, timeout=0.3)
    except Exception as exc:
        print("打不开 %s：%s" % (port, exc))
        print("→ 多半是别的程序占着（关掉 VOFA+ / SecureCRT）")
        return 1

    def drain(sec: float) -> bytes:
        buf = b""
        end = time.time() + sec
        while time.time() < end:
            n = s.in_waiting
            if n:
                buf += s.read(n)
            else:
                time.sleep(0.02)
        return buf

    drain(0.3)                      # 丢掉上电残留
    s.write(b"\r\n")
    time.sleep(0.3)
    boot = drain(0.6)
    if not boot:
        print("端口 %s 打开了，但板子没有回任何东西。" % port)
        print("→ 板子可能没启动完，或者按一下 RST")
        s.close()
        return 2

    print("[%s] 连接正常" % port)

    if args.script_file:
        with open(args.script_file, "r", encoding="utf-8") as f:
            body = f.read()
        s.write(b"python3 - <<'PYEOF'\n")
        time.sleep(0.1)
        for line in body.splitlines():
            s.write(line.encode("utf-8") + b"\n")
            time.sleep(0.01)
        s.write(b"PYEOF\n")
        time.sleep(args.wait)
        sys.stdout.write(drain(args.wait).decode("utf-8", "replace"))
        s.close()
        return 0

    if args.cmd:
        s.write(args.cmd.encode("utf-8") + b"\r\n")
        time.sleep(0.2)
        out = drain(args.wait)
        sys.stdout.write(out.decode("utf-8", "replace"))
    s.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())