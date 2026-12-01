"""任务层回归测试：`$G` 帧、角度编译、轨迹精度。

    run.cmd scripts\\test_mission.py

四个检查项：
    [A] `$G` 帧编解码 + 校验（下位机解析错了，后面全是白搭）
    [B] 几何自洽：角度反算回纸面，和本该画的位置比
    [C] 可行性：角速度/角加速度不超限，时长符合赛题
    [D] 落点精度：虚拟云台跑一遍，看实际画出来偏多少（判定线 5 mm）

不 sleep、不连硬件，几秒跑完，改完轨迹代码随手跑一次。
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import gcode, mission                                   # noqa: E402
from vision.config import Config                                    # noqa: E402
from vision.paper import paper_corner_mm, synthetic_paper           # noqa: E402
from vision.targeting import Mount, PaperTargeter                   # noqa: E402
from vision.trajectory import dwell_markers                         # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print("[%s] %-40s %s" % ("PASS" if ok else "FAIL", name, detail))


def feed(turret, compiled, rate_hz: float = 100.0, lead_s: float = 0.05) -> None:
    """按 100 Hz 把轨迹灌进虚拟云台，不 sleep。

    lead_s 要和 MissionRunner 的默认值一致：它补偿链路延时，
    少了这一项正弦会从 2.8 mm 掉到 4.4 mm，逼近 5 mm 判定线。
    """
    dt = 1.0 / rate_hz
    t, seq = 0.0, 0
    while t <= compiled.duration + 1e-9:
        yaw, pitch, laser = compiled.sample(
            min(compiled.duration, max(0.0, t + lead_s)))
        turret.send(seq, compiled.mode, yaw, pitch, laser)
        t += dt
        seq += 1


def setup():
    cfg = Config()
    calib = synthetic_paper(cfg=cfg.paper)
    mount = Mount.from_fov(1280, 720, 62.0)
    t = PaperTargeter(calib, mount)
    t.set_paper_cfg(cfg.paper)
    return cfg, calib, t


def main() -> int:
    cfg, calib, targeter = setup()
    paper = cfg.paper
    print("仿真纸面 1280x720，焦点 1.5 m\n")

    # ---------------- [A] $G 编解码 ----------------
    cases = [(0, 1, 0.0, 0.0, False), (1024, 2, -18.30, 4.50, True),
             (65535, 3, 179.99, -179.99, True), (7, 4, -0.01, 0.01, False)]
    ok = True
    for seq, mode, yaw, pitch, laser in cases:
        raw = gcode.encode_g(seq, mode, yaw, pitch, laser)
        got = gcode.decode_g(raw.decode().strip())
        if got is None:
            ok = False
            break
        same = (got["seq"] == seq and got["mode"] == mode
                and abs(got["yaw"] - yaw) <= 0.005 and abs(got["pitch"] - pitch) <= 0.005
                and got["laser"] == laser and got["valid"])
        ok = ok and same
    check("$G 编解码往返（含负角/小数）", ok,
          gcode.encode_g(*cases[1]).decode().strip())

    bad = gcode.decode_g("$G,1,1,0,0,0,1*00")
    flipped = bytearray(gcode.encode_g(1, 1, 10.0, 10.0, True))
    flipped[6] = ord("9") if flipped[6] != ord("9") else ord("8")
    check("坏校验被拒绝", bad is None and gcode.decode_g(flipped.decode().strip()) is None)

    # ---------------- [B] 几何自洽 ----------------
    geo_bad = []
    plans = {}
    for mode in ("target", "sine", "circle"):
        plan = mission.make_plan(mode, paper, amplitude_mm=30.0, period_s=1.5,
                                 radius_mm=80.0, circle_period_s=8.0)
        comp = mission.compile_plan(plan, targeter, approach_s=0.6, rate_hz=200.0)
        plans[mode] = comp
        g = mission.verify_geometry(comp, targeter)
        if g["max_mm"] > 0.01:
            geo_bad.append("%s %.3fmm" % (mode, g["max_mm"]))
    check("角度↔纸面 往返自洽（<0.01mm）", not geo_bad, " ".join(geo_bad) or "全部 0.000")

    # ---------------- [C] 可行性 ----------------
    st = plan_st = plans["target"].stats()
    dur_ok = plans["target"].duration <= 5.0
    acc_ok = max(st["a_yaw"], st["a_pitch"]) <= 2000.0
    check("打靶：4 点在 5 s 内完成", dur_ok, "%.2f s" % plans["target"].duration)
    check("打靶：角加速度 ≤2000 °/s²", acc_ok,
          "yaw %.0f / pitch %.0f" % (st["a_yaw"], st["a_pitch"]))

    marks = dwell_markers(mission.make_plan("target", paper), min_hold_s=0.2)
    holds = [b - a for a, b in marks]
    check("打靶：4 段停留且每段 <0.5 s",
          len(marks) == 4 and all(0.2 <= h < 0.5 for h in holds),
          "停留 %s" % [round(h, 2) for h in holds])

    s_st = plans["sine"].stats()
    c_st = plans["circle"].stats()
    check("正弦/画圆角加速度 ≤2000 °/s²",
          max(s_st["a_pitch"], c_st["a_pitch"]) <= 2000.0,
          "正弦 %.0f / 圆 %.0f" % (s_st["a_pitch"], c_st["a_pitch"]))
    check("画圆时长 ≤50 s", plans["circle"].duration <= 50.0,
          "%.2f s" % plans["circle"].duration)

    # ---------------- [D] 落点精度 ----------------
    limits = {"target": 1.0, "sine": 5.0, "circle": 5.0}
    for mode, comp in plans.items():
        turret = gcode.VirtualTurret()
        feed(turret, comp)
        err = mission.trace_error(comp, targeter, turret.actual)
        pts = np.array([targeter.angle_to_paper(y, p) for _, y, p, _ in turret.actual])
        lz = np.array([a[3] for a in turret.actual], dtype=bool)

        if mode == "sine":
            pick = pts[lz]
            amp = (pick[:, 1].max() - pick[:, 1].min()) / 2.0
            ok = err["max_mm"] < limits[mode] and abs(amp - 30.0) < 0.6
            detail = "误差 %.2f mm，幅值 %.2f mm" % (err["max_mm"], amp)
        elif mode == "circle":
            pick = pts[lz]
            r = np.hypot(pick[:, 0], pick[:, 1])
            closure = float(np.hypot(*(pick[-1] - pick[0])))
            ok = (err["max_mm"] < limits[mode] and closure < 5.0
                  and abs(r.mean() - 80.0) < 4.0)
            detail = "误差 %.2f mm，R=%.2f，闭合 %.2f" % (err["max_mm"], r.mean(), closure)
        else:
            ok = err["max_mm"] < limits[mode]
            detail = "误差 %.2f mm" % err["max_mm"]
        check("%s 落点误差 <%.1f mm" % (mode, limits[mode]), ok, detail)

    print("\n" + "-" * 62)
    print("通过 %d/%d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("失败：%s" % "、".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())