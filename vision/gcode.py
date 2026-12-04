"""`$G` 帧：绘图/打靶用的绝对角度指令，以及三种"接收端"。

为什么单独一个模块：
    跟踪移动目标用 `$V`（相对偏差，闭环）；画正弦/画圆必须用 `$G`（绝对角度，开环播放）。
    两条链路完全不同，混在一起，赛场上最容易改错地方。

帧格式（100 Hz，详见 docs/视觉-下位机对接.md 第 3 节）：
    $G,seq,mode,yaw_cdeg,pitch_cdeg,laser,flags*XX
    mode  1=四点打靶 2=正弦 3=画圆 4=回中
    flags bit0=本帧有效 bit1=故障

接收端三选一：
    SerialSink      真串口，发给下位机
    RecordSink      只记录，用于跑通流程不接硬件
    VirtualTurret   虚拟云台：模拟延时+微步量化+位置环滞后，用来验证轨迹画得准不准
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from .protocol import checksum

MODE_HOME = 4
MODE_TARGET = 1
MODE_SINE = 2
MODE_CIRCLE = 3

MODE_NAME = {MODE_TARGET: "targets", MODE_SINE: "sine",
             MODE_CIRCLE: "circle", MODE_HOME: "home"}
NAME_MODE = {v: k for k, v in MODE_NAME.items()}


def _cdeg(deg: float) -> int:
    return int(round(max(-30000.0, min(30000.0, deg)) * 100))


def encode_g(seq: int, mode: int, yaw_deg: float, pitch_deg: float,
             laser: bool, valid: bool = True, fault: bool = False) -> bytes:
    """拼一帧 `$G`。角度单位 0.01°，与 `$V` 里的角度字段一致。"""
    flags = (1 if valid else 0) | (2 if fault else 0)
    payload = "G,%d,%d,%d,%d,%d,%d" % (
        int(seq) & 0xFFFF, int(mode), _cdeg(yaw_deg), _cdeg(pitch_deg),
        1 if laser else 0, flags)
    return ("$" + payload + "*" + checksum(payload) + "\r\n").encode("ascii")


def decode_g(line: str) -> Optional[dict]:
    """解析一帧 `$G`（自测和回放用）。"""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, _, cks = line[1:].partition("*")
    if checksum(body).upper() != cks.strip().upper():
        return None
    parts = body.split(",")
    if len(parts) < 7 or parts[0] != "G":
        return None
    try:
        return {
            "seq": int(parts[1]),
            "mode": int(parts[2]),
            "yaw": int(parts[3]) / 100.0,
            "pitch": int(parts[4]) / 100.0,
            "laser": parts[5] == "1",
            "flags": int(parts[6]),
            "valid": bool(int(parts[6]) & 1),
        }
    except ValueError:
        return None


# ---------------------------------------------------------------- 接收端
class Sink:
    """接收端接口：send() 必须是非阻塞或极快的，主循环按 100 Hz 调它。"""

    ok = True
    sent = 0
    error = ""

    def send(self, seq: int, mode: int, yaw: float, pitch: float, laser: bool) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


class RecordSink(Sink):
    """只记录不发送，用来在没接硬件时跑完整流程。"""

    def __init__(self) -> None:
        self.frames: List[dict] = []

    def send(self, seq, mode, yaw, pitch, laser) -> None:
        self.frames.append({"seq": seq, "mode": mode, "yaw": yaw,
                            "pitch": pitch, "laser": laser})
        self.sent += 1


class SerialSink(Sink):
    """真串口。写失败只置 ok=False，绝不抛异常打断绘图。

    ser 可以传一个**已经打开**的句柄：`--wait-key` 模式下要先在同一个串口上
    读 `$K`（按键），读完直接拿这个句柄继续发 `$G`，免得关了再开丢帧。
    """

    def __init__(self, port: str, baud: int = 115200, ser=None) -> None:
        self.port, self.baud = port, baud
        self._ser = ser
        # 干跑（loop:// 等虚拟口）时置 True：没人读的话它内部只有 4 KB 缓冲，
        # 写满就抛 Full。真串口数据是发出去的，不需要读回来。
        self.drain = False

    def drain_read(self) -> None:
        if self._ser is None:
            return
        try:
            n = self._ser.in_waiting
            if n:
                self._ser.read(n)
        except Exception:
            pass

    def open(self) -> bool:
        if self._ser is not None:          # 句柄是外面传进来的，已经开好了
            self.ok = True
            return True
        try:
            import serial
            self._ser = serial.Serial(self.port, self.baud, timeout=0, write_timeout=0.02)
            self.ok = True
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False
        return self.ok

    def send(self, seq, mode, yaw, pitch, laser) -> None:
        if not self.ok or self._ser is None:
            return
        try:
            self._ser.write(encode_g(seq, mode, yaw, pitch, laser))
            self.sent += 1
        except Exception as exc:
            # 带上异常类型：pyserial 有些异常（如 Full）str() 是空的，
            # 只留 str 的话现场只会看到"发送失败："后面什么都没有
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass


class VirtualTurret(Sink):
    """虚拟云台：把指令变成"实际打到哪"，用来在没有硬件时验证精度。

    三个真实存在、且必须建模的效应：
      1. 传输/控制延时 delay_ms —— 指令到电机真正动起来的间隔；
      2. 微步量化 step_deg      —— 1.8° 电机 256 细分 = 0.00703°，不用更细；
      3. 位置环滞后 tau_s       —— 编码器闭环跟目标的响应，一阶近似够用。

    没建模失步和齿隙：真机如果画歪，先怀疑这两项，而不是怀疑视觉算错。
    """

    def __init__(self, delay_ms: float = 20.0, step_deg: float = 0.00703,
                 tau_s: float = 0.03, max_rate_dps: float = 240.0,
                 dt: float = 0.01) -> None:
        self.delay_ms = delay_ms
        self.step_deg = step_deg
        self.tau_s = tau_s
        self.max_rate_dps = max_rate_dps
        self.dt = dt
        self._buf: List[Tuple[float, float]] = []
        self.pos = [0.0, 0.0]          # yaw, pitch 实际角度
        self.actual: List[Tuple[float, float, float, bool]] = []   # t, yaw, pitch, laser
        self.t = 0.0

    def _quant(self, v: float) -> float:
        return round(v / self.step_deg) * self.step_deg

    def send(self, seq, mode, yaw, pitch, laser) -> None:
        n = max(1, int(round(self.delay_ms / 1000.0 / self.dt)))
        self._buf.append((yaw, pitch))
        while len(self._buf) > n:
            ty, tp = self._buf.pop(0)
            k = min(1.0, self.dt / max(self.tau_s, 1e-6))
            out = []
            for i, target in enumerate((ty, tp)):
                d = (target - self.pos[i]) * k
                lim = self.max_rate_dps * self.dt
                d = max(-lim, min(lim, d))
                self.pos[i] = self._quant(self.pos[i] + d)
                out.append(self.pos[i])
            self.t += self.dt
            self.actual.append((self.t, out[0], out[1], laser))
        self.sent += 1