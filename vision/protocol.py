"""下位机通信协议：一行 ASCII，带异或校验，50Hz 推送。

为什么用 ASCII 而不是二进制？
    现场调试时串口助手直接能看懂，出问题不用猜字节序。
    50Hz × 110 字节 ≈ 44 kbps，115200 波特率够用。

帧格式（$ 开头，* 后跟两位十六进制异或校验，\\r\\n 结尾）：
    $V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf,age,flags*XX

    seq        : 帧序号，掉帧一眼看出来
    state      : 0=SEARCHING 1=DETECTED 2=TRACKING 3=STABLE 4=LOCKED 5=LOST
    id         : 轨迹编号，-1 表示无目标
    cls/color  : 类别、颜色（颜色未知时给 UNKNOWN）
    u,v        : 瞄准点像素坐标（已做延迟补偿），-32768 表示无目标
    ex_cdeg    : 目标相对光轴的水平角偏差，单位 0.01°，正=偏右  ← 位置环用这个
    ey_cdeg    : 竖直角偏差，正=偏下（图像 v 向下）
    yaw_cdeg   : 角速度指令，单位 0.01°/s，正=右转   ← 速度环/前馈用这个
    pitch_cdeg : 角速度指令，正=下转
    conf       : 置信度 ×1000
    age        : 该帧视觉处理耗时 ms
    flags      : bit0=valid（可执行） bit1=search bit2=颜色未知

两套指令怎么选：
    云台/舵机做位置环 → 直接用 ex/ey（角度偏差），下位机自己 PID；
    舵机做速度环或小车差速 → 用 yaw/pitch（角速度），视觉端已经算好 PD。
    不知道怎么选就先只用 ex/ey，把 yaw/pitch 当参考。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from .stability import State

STATE_CODE = {
    State.SEARCHING: 0, State.DETECTED: 1, State.TRACKING: 2,
    State.STABLE: 3, State.LOCKED: 4, State.LOST: 5,
}
CODE_STATE = {v: k for k, v in STATE_CODE.items()}
NO_TARGET = -32768
PROTO_VERSION = 2


def checksum(payload: str) -> str:
    x = 0
    for ch in payload.encode("ascii", "ignore"):
        x ^= ch
    return "%02X" % x


def _cdeg(v: Optional[float]) -> int:
    if v is None:
        return NO_TARGET
    return int(round(max(-30000.0, min(30000.0, v)) * 100))


def encode(seq: int, state: State, track_id: Optional[int], cls_name: str,
           color: str, u: Optional[float], v: Optional[float],
           ex_deg: Optional[float], ey_deg: Optional[float],
           yaw_rate: float, pitch_rate: float, conf: float, age_ms: float,
           valid: bool, search: bool) -> bytes:
    flags = (1 if valid else 0) | (2 if search else 0) | (4 if color == "UNKNOWN" else 0)
    payload = "V,%d,%d,%d,%s,%s,%d,%d,%d,%d,%d,%d,%d,%d,%d" % (
        seq, STATE_CODE.get(state, 0), -1 if track_id is None else track_id,
        (cls_name or "-")[:12].replace(",", "_"), (color or "UNKNOWN")[:8],
        NO_TARGET if u is None else int(round(u)),
        NO_TARGET if v is None else int(round(v)),
        _cdeg(ex_deg), _cdeg(ey_deg),
        _cdeg(yaw_rate), _cdeg(pitch_rate),
        int(round(max(0.0, min(1.0, conf)) * 1000)),
        int(round(max(0.0, min(60000.0, age_ms)))),
        flags,
    )
    return ("$" + payload + "*" + checksum(payload) + "\r\n").encode("ascii")


def encode_s(seq: int, yaw_deg: float, pitch_deg: float, err_flags: int = 0) -> bytes:
    """`$S` 上行回传：STM32 的**实际**编码器角度（0.01°）。

    STM32 通过同一条串口把 `$S` 回给上位机（香橙派），视觉端拿它做两件事：
        ① 标定链路延时——对比"指令角度序列"和"实际角度序列"的时间差；
        ② 判断是否到位——打靶时提前关激光，少拖尾。
    """
    payload = "S,%d,%d,%d,%d" % (int(seq) & 0xFFFF, _cdeg(yaw_deg),
                                 _cdeg(pitch_deg), int(err_flags) & 0xFF)
    return ("$" + payload + "*" + checksum(payload) + "\r\n").encode("ascii")


def decode_s(line: str) -> Optional[dict]:
    """解析 `$S` 上行帧。不是 `$S` 或校验错就返回 None。

    两种格式都认（下位机可能是早先的 v1，也可能是带计数的 v2）：

        v1: $S,seq,yaw_cdeg,pitch_cdeg,err_flags
        v2: $S,seq,yaw_cdeg,pitch_cdeg,rx_ok,rx_err,last_g_seq,flags

    v2 是给联调用的。v1 只能回角度，回答不了"你到底解析成功没有"；
    v2 带了 rx_ok / last_g_seq，上位机拿这两个数就能算出丢帧率。
    """
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, cks = line[1:].rsplit("*", 1)
    if checksum(body).upper() != cks.strip().upper():
        return None
    parts = body.split(",")
    if parts[0] != "S" or len(parts) not in (5, 8):
        return None
    try:
        out = {
            "seq": int(parts[1]) & 0xFFFF,
            "yaw": int(parts[2]) / 100.0,
            "pitch": int(parts[3]) / 100.0,
            "version": 1 if len(parts) == 5 else 2,
        }
        if out["version"] == 1:
            out["err_flags"] = int(parts[4])
            out["flags"] = out["err_flags"]
            out["rx_ok"] = None
            out["rx_err"] = None
            out["last_g_seq"] = None
        else:
            out["rx_ok"] = int(parts[4])
            out["rx_err"] = int(parts[5])
            out["last_g_seq"] = int(parts[6]) & 0xFFFF
            out["flags"] = int(parts[7])
            out["err_flags"] = out["flags"]
    except ValueError:
        return None
    return out


S_FLAGS = (
    (0x01, "云台就绪"),
    (0x02, "激光亮"),
    (0x04, "接收溢出"),
    (0x08, "串口错误"),
    (0x10, "键盘就绪"),
    (0x20, "CAN 活跃"),
)


def describe_s_flags(flags: int) -> str:
    """把 `$S` 的 flags 位翻译成人话，终端里直接看得懂。"""
    names = [text for bit, text in S_FLAGS if flags & bit]
    return " ".join(names) if names else "无"


def encode_k(seq: int, mode: int, a_mm: int = 0, t_ms: int = 0, r_mm: int = 0,
             complete: bool = False, cleared: bool = False) -> bytes:
    """`$K` 上行：车上按键选的任务和参数（F407 → 上位机）。

    为什么要有这条帧：赛题要求**模式必须由车上按键切换**，但 A/T/R 三个参数
    是喂给视觉的（视觉要按它编译轨迹）。按键在下位机、参数在上位机，中间就需要
    这么一行 ASCII 把它们接起来。

    下位机每 500 ms 补发一次，直到看见第一帧 `$G`（说明上位机已经开始执行），
    这样上位机哪怕晚启动几秒也不会漏掉按键结果。

        $K,seq,mode,a_mm,t_ms,r_mm,flags*XX
        flags bit0=1 参数齐全可以开始；bit0=0 只是"正在输入"，
             用来让上位机的大屏实时显示按到第几位（省一个 OLED）
    """
    flags = (1 if complete else 0) | (2 if cleared else 0)
    payload = "K,%d,%d,%d,%d,%d,%d" % (int(seq) & 0xFFFF, int(mode), int(a_mm),
                                       int(t_ms), int(r_mm), flags)
    return ("$" + payload + "*" + checksum(payload) + "\r\n").encode("ascii")


def decode_k(line: str) -> Optional[dict]:
    """解析 `$K`。不是 `$K` 或校验错就返回 None。"""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, cks = line[1:].rsplit("*", 1)
    if checksum(body).upper() != cks.strip().upper():
        return None
    parts = body.split(",")
    if parts[0] != "K" or len(parts) != 7:
        return None
    try:
        flags = int(parts[6])
        return {"seq": int(parts[1]), "mode": int(parts[2]),
                "a_mm": int(parts[3]), "t_ms": int(parts[4]), "r_mm": int(parts[5]),
                "flags": flags, "complete": bool(flags & 1), "cleared": bool(flags & 2)}
    except ValueError:
        return None


def decode(line: str) -> Optional[dict]:
    """解析一帧 `$V`。兼容老的 13 字段格式（没有 ex/ey），便于回放旧日志。"""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, cks = line[1:].rsplit("*", 1)
    if checksum(body).upper() != cks.strip().upper():
        return None
    parts = body.split(",")
    if parts[0] != "V" or len(parts) not in (13, 15):
        return None
    try:
        if len(parts) == 15:
            return {
                "seq": int(parts[1]), "state": CODE_STATE.get(int(parts[2]), State.SEARCHING),
                "track_id": int(parts[3]), "cls": parts[4], "color": parts[5],
                "u": int(parts[6]), "v": int(parts[7]),
                "ex_deg": int(parts[8]) / 100.0, "ey_deg": int(parts[9]) / 100.0,
                "yaw_rate": int(parts[10]) / 100.0, "pitch_rate": int(parts[11]) / 100.0,
                "conf": int(parts[12]) / 1000.0, "age_ms": int(parts[13]),
                "valid": bool(int(parts[14]) & 1), "search": bool(int(parts[14]) & 2),
                "version": 2,
            }
        return {
            "seq": int(parts[1]), "state": CODE_STATE.get(int(parts[2]), State.SEARCHING),
            "track_id": int(parts[3]), "cls": parts[4], "color": parts[5],
            "u": int(parts[6]), "v": int(parts[7]),
            "ex_deg": None, "ey_deg": None,
            "yaw_rate": int(parts[8]) / 100.0, "pitch_rate": int(parts[9]) / 100.0,
            "conf": int(parts[10]) / 1000.0, "age_ms": int(parts[11]),
            "valid": bool(int(parts[12]) & 1), "search": bool(int(parts[12]) & 2),
            "version": 1,
        }
    except ValueError:
        return None


class SerialLink:
    """独立线程按固定频率发最新帧，绝不阻塞视觉主循环。"""

    def __init__(self, port: str, baud: int, rate_hz: float = 50.0):
        self.port, self.baud, self.rate_hz = port, baud, rate_hz
        self._latest: Optional[bytes] = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ser = None
        self.ok = False
        self.sent = 0
        self.error = ""

    def open(self) -> bool:
        try:
            import serial  # pyserial
            self._ser = serial.Serial(self.port, self.baud, timeout=0, write_timeout=0.02)
            self.ok = True
        except Exception as exc:  # 现场没插串口也要能跑视觉
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.ok = False
            return False
        self._thread = threading.Thread(target=self._loop, name="serial-tx", daemon=True)
        self._thread.start()
        return True

    def publish(self, frame: bytes) -> None:
        with self._lock:
            self._latest = frame

    def _loop(self) -> None:
        period = 1.0 / max(1.0, self.rate_hz)
        next_t = time.perf_counter()
        while not self._stop.is_set():
            now = time.perf_counter()
            if now < next_t:
                time.sleep(min(period, next_t - now))
                continue
            next_t += period
            with self._lock:
                buf = self._latest
            if buf is None or not self.ok:
                continue
            try:
                self._ser.write(buf)
                self.sent += 1
            except Exception as exc:
                self.error = str(exc)
                self.ok = False

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self.ok = False