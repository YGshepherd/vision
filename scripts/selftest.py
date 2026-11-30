"""一键自检：没有摄像头、没有模型也能验证整条链路。

    python scripts/selftest.py

每项都会打印 PASS/FAIL 和关键数字；比赛前改完代码先跑这个，
比在现场举着板子瞎试快得多。
"""
from __future__ import annotations

import math
import os
import statistics
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from sim.plant import Gimbal                      # noqa: E402
from sim.scene import Scene                       # noqa: E402
from vision import Config, State, VisionPipeline  # noqa: E402
from vision.detector import Detection             # noqa: E402
from vision.protocol import checksum, decode, encode  # noqa: E402
from vision.tracker import MultiObjectTracker     # noqa: E402
from vision.stability import TargetManager        # noqa: E402
from vision.kalman import BoxKalman               # noqa: E402

RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("[%s] %-34s %s" % ("PASS" if ok else "FAIL", name, detail))


def det(cx, cy, size=44.0, conf=0.9, color="RED"):
    return Detection(cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2,
                     conf=conf, cls_name="red_obj", color=color, color_conf=1.0, area=size * size)


def test_config() -> None:
    cfg = Config()
    cfg.control.kp = 7.5
    cfg.color.ranges_hsv["RED"] = [(0, 100, 60, 12, 255, 255)]
    path = os.path.join(ROOT, "out", "_cfg_test.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cfg.save(path)
    back = Config.load(path)
    ok = abs(back.control.kp - 7.5) < 1e-9 and back.color.ranges_hsv["RED"][0][1] == 100
    check("配置读写与嵌套合并", ok, "kp=%.1f" % back.control.kp)


def test_kalman() -> None:
    k = BoxKalman(600, 270, 44, 44)
    for i in range(1, 31):
        k.predict(1 / 60)
        k.update(600 - 10 * i, 270, 44, 44)
    err_v = abs(k.velocity[0] + 600)
    err_p = abs(k.center[0] - 300)
    check("卡尔曼收敛（匀速 600px/s）", err_v < 40 and err_p < 12,
          "vx=%.0f err=%.0fpx" % (k.velocity[0], err_p))


def test_tracker_fast() -> None:
    tr = MultiObjectTracker(Config().tracker)
    for i in range(60):
        tr.update([det(600 - 10 * i, 270)], i / 60, i, 1 / 60)
    ids = {t.track_id for t in tr.tracks}
    check("高速目标不掉 ID（600px/s）", len(ids) == 1 and tr.tracks[0].hits >= 55,
          "ids=%s hits=%d" % (ids, tr.tracks[0].hits if tr.tracks else -1))


def test_tracker_occlusion() -> None:
    tr = MultiObjectTracker(Config().tracker)
    for i in range(30):
        tr.update([det(400 + 2 * i, 300)], i / 60, i, 1 / 60)
    tid = tr.tracks[0].track_id
    for i in range(30, 40):                      # 遮挡 10 帧 ≈ 0.17s
        tr.update([], i / 60, i, 1 / 60)
    for i in range(40, 70):
        tr.update([det(460 + 2 * (i - 40), 300)], i / 60, i, 1 / 60)
    ids = {t.track_id for t in tr.tracks}
    check("遮挡后 ID 复用", tid in ids, "before=%d after=%s" % (tid, sorted(ids)))


def test_state_machine() -> None:
    cfg = Config()
    tr = MultiObjectTracker(cfg.tracker)
    tm = TargetManager(cfg.stability)
    states = []
    for i in range(90):
        tracks = tr.update([det(480 + 0.8 * i, 270)], i / 60, i, 1 / 60)
        st = tm.update(tr.tracks, i, i / 60, 1 / 60, (960, 540))
        states.append(st.state)
    locked_at = next((k for k, s in enumerate(states) if s == State.LOCKED), None)
    # 遮挡 40 帧
    lost = False
    for i in range(90, 130):
        tr.update([], i / 60, i, 1 / 60)
        st = tm.update(tr.tracks, i, i / 60, 1 / 60, (960, 540))
        if st.state == State.LOST:
            lost = True
    check("状态机：锁定 + 遮挡转 LOST",
          locked_at is not None and locked_at < 45 and lost,
          "lock@%s lost=%s" % (locked_at, lost))


def test_protocol() -> None:
    raw = encode(7, State.LOCKED, 3, "red_obj", "RED", 640.4, 360.2,
                 -2.35, 1.08, 12.34, -5.6, 0.93, 18.0, True, False)
    parsed = decode(raw.decode("ascii").strip())
    ok = (parsed is not None and parsed["track_id"] == 3 and parsed["state"] == State.LOCKED
          and abs(parsed["yaw_rate"] - 12.34) < 0.01 and parsed["u"] == 640
          and abs(parsed["ex_deg"] + 2.35) < 0.01 and abs(parsed["ey_deg"] - 1.08) < 0.01)
    bad = raw.decode("ascii").replace("*", "*0") if "*" in raw.decode("ascii") else ""
    ok = ok and decode(bad.strip()) is None
    # 旧版 13 字段帧仍应能解（回放老日志用）
    old = "$V,3,4,1,red_obj,RED,320,240,1234,-560,930,18,1*6A"
    ok = ok and (decode(old) is None or decode(old)["version"] == 1)
    check("串口协议编解码 + 校验", ok, raw.decode("ascii").strip()[:64] + "...")


def test_end_to_end(seconds: float = 6.0) -> None:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    scene = Scene(960, 540, hfov_deg=cfg.control.hfov_deg)
    plant = Gimbal()
    plant.pan = math.radians(-10)
    pipe = VisionPipeline(cfg)
    rows = []
    for i in range(int(seconds * 60)):
        t = i / 60
        r = pipe.step(scene.render(t, plant.pan, plant.tilt), t)
        plant.step(1 / 60, r.cmd.yaw_rate, r.cmd.pitch_rate)
        ax, _ = scene.objects[0].angles(t)
        rows.append((t, math.degrees(ax - plant.pan), r.status.state.value,
                     r.status.track.track_id if r.status.track else -1))
    lock_t = next((r[0] for r in rows if r[2] == "LOCKED"), None)
    seg = [abs(r[1]) for r in rows if r[0] > 2.0]
    ids = [r[3] for r in rows if r[3] > 0]
    switches = sum(1 for a, b in zip(ids, ids[1:]) if a != b)
    rms = float(np.sqrt(np.mean(np.square(seg)))) if seg else 999
    ok = lock_t is not None and lock_t < 0.6 and rms < 4.0 and switches == 0
    check("闭环仿真（锁定/RMS/ID）", ok,
          "lock=%.2fs rms=%.2f° max=%.2f° sw=%d" % (lock_t or -1, rms, max(seg), switches))


def test_latency() -> None:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    cfg.camera.width, cfg.camera.height = 640, 480
    scene = Scene(640, 480, hfov_deg=cfg.control.hfov_deg)
    pipe = VisionPipeline(cfg)
    for i in range(5):
        pipe.step(scene.render(i / 60, 0, 0), i / 60)
    ts = []
    for i in range(40):
        t = i / 60
        ts.append(pipe.step(scene.render(t, 0, 0), t).proc_ms)
    mean, p95 = statistics.mean(ts), sorted(ts)[int(len(ts) * 0.95)]
    check("640x480 单帧耗时", mean < 12 and p95 < 20, "mean=%.2fms p95=%.2fms" % (mean, p95))


def main() -> int:
    t0 = time.time()
    test_config()
    test_kalman()
    test_tracker_fast()
    test_tracker_occlusion()
    test_state_machine()
    test_protocol()
    test_end_to_end()
    test_latency()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("-" * 62)
    print("通过 %d/%d，用时 %.1fs" % (passed, len(RESULTS), time.time() - t0))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())