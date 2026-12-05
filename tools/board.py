"""和 DR1 板子的串口控制台说话（自动找 CH340，不用记 COM 号）。

板子的 DEBUG UART1 用的是 CH340（VID:PID = 1A86:7523），Windows 每次拔插
都会重新分配 COM 号（COM8 → COM7 → ...），所以这里按 VID:PID 找，不写死端口。

这根线接触不良时会中途掉线（设备从系统里消失），所以整个操作有重连重试：
最多试 3 次，每次都重新找端口。

用法：

    python tools/board.py                        # 找端口、发个回车、看提示符
    python tools/board.py --cmd "ls /dev/sd*"    # 跑一条命令
    python tools/board.py --script-file x.py     # 把脚本送到板子上执行
    python tools/board.py --list                 # 列出所有串口

注意：板子的串口终端**一次只能被一个程序占用**。运行前请关掉 VOFA+ /
SecureCRT 之类的工具，否则会报 PermissionError 或 "device not functioning"。
"""
from __future__ import annotations

import argparse
import sys
import time


def find_port(explicit: str | None, timeout_s: float = 8.0) -> str | None:
    """找 CH340 的串口。timeout_s > 0 时轮询等待它出现。"""
    if explicit:
        return explicit
    from serial.tools import list_ports

    deadline = time.time() + max(0.0, timeout_s)
    while True:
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


def run_once(port: str, baud: int, payload: bytes | None, wait: float,
             need_alive: bool) -> tuple[int, str]:
    """连一次、做一件事。返回 (返回码, 输出)。返回码 0=成功。"""
    import serial

    try:
        s = serial.Serial(port, baud, timeout=0.3)
    except Exception as exc:
        return 1, "打不开 %s：%s\n→ 多半是别的程序占着（关掉 VOFA+ / SecureCRT）" % (port, exc)

    def drain(sec: float) -> bytes:
        buf = b""
        end = time.time() + sec
        while time.time() < end:
            try:
                n = s.in_waiting
                if n:
                    buf += s.read(n)
                else:
                    time.sleep(0.02)
            except Exception:
                break               # 掉线了，交给上层重连
        return buf

    try:
        drain(0.3)
        s.write(b"\r\n")
        time.sleep(0.3)
        boot = drain(0.6)
        if need_alive and not boot:
            s.close()
            return 2, "端口 %s 打开了，但板子没有回任何东西。\n→ 板子可能没启动完，或者按一下 RST" % port

        head = "[%s] 连接正常\n" % port
        if payload is None:
            s.close()
            return 0, head

        for line in payload.splitlines(keepends=True):
            s.write(line)
            time.sleep(0.01)
        out = drain(wait)
        s.close()
        return 0, head + out.decode("utf-8", "replace")
    except Exception as exc:
        try:
            s.close()
        except Exception:
            pass
        return 3, "通信中断：%s" % exc


def main() -> int:
    ap = argparse.ArgumentParser(description="DR1 板子串口客户端")
    ap.add_argument("--port", default=None, help="不指定则自动找 CH340")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--cmd", default=None, help="要执行的命令")
    ap.add_argument("--script-file", default=None,
                    help="把本地 .py 送到板子上用 python3 执行（heredoc）")
    ap.add_argument("--wait", type=float, default=1.5, help="命令后等多久收输出（秒）")
    ap.add_argument("--wait-port", type=float, default=8.0,
                    help="等 CH340 出现最多多少秒")
    ap.add_argument("--list", action="store_true", help="只列出串口")
    ap.add_argument("--retries", type=int, default=3, help="掉线后最多重试几次")
    args = ap.parse_args()

    try:
        import serial  # noqa: F401
        from serial.tools import list_ports
    except ImportError:
        print("缺 pyserial：pip install pyserial")
        return 1

    if args.list:
        for p in list_ports.comports():
            print("%-8s %-40s %s" % (p.device, p.description or "", p.hwid or ""))
        return 0

    payload = None
    if args.script_file:
        with open(args.script_file, "r", encoding="utf-8") as f:
            body = f.read()
        payload = (b"python3 - <<'PYEOF'\n"
                   + "\n".join(body.splitlines()).encode("utf-8")
                   + b"\nPYEOF\n")
    elif args.cmd:
        payload = args.cmd.encode("utf-8") + b"\r\n"

    last = (1, "没找到 CH340 串口。检查：\n"
               "  1) DEBUG UART1 那根 USB 线插好了吗\n"
               "  2) 板子通电了吗\n"
               "  3) 设备管理器里有没有 USB-SERIAL CH340")

    for attempt in range(1, max(1, args.retries) + 1):
        port = find_port(args.port, args.wait_port)
        if port is None:
            last = (1, "[第 %d 次] 没找到 CH340 串口（设备可能掉了）" % attempt)
            time.sleep(1.0)
            continue
        rc, out = run_once(port, args.baud, payload, args.wait, need_alive=True)
        print(out, end="")
        if rc in (0, 2):
            return rc if payload is None else 0
        last = (rc, out)
        print("[第 %d 次失败，重连再试…]" % attempt)
        time.sleep(1.0)

    print(last[1])
    return last[0]


if __name__ == "__main__":
    sys.exit(main())