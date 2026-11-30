"""仿真跑通全链路：场景 -> 检测 -> 跟踪 -> 锁定 -> 云台闭环。

用法：
    python scripts/run_sim.py                       # 出视频、动图、指标、曲线
    python scripts/run_sim.py --compare             # 三组控制参数对比
    python scripts/run_sim.py --no-video --duration 8
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from sim.plant import Gimbal                      # noqa: E402
from sim.scene import Scene                       # noqa: E402
from tools.plot import line_chart                 # noqa: E402
from vision import Config, State, VisionPipeline  # noqa: E402
from vision import overlay                        # noqa: E402

OUT = os.path.join(ROOT, "out")
OCCLUSION = (7.0, 7.45)


def simulate(cfg: Config, duration: float = 12.0, fps: int = 60,
             video_path: str | None = None, gif_every: int = 0,
             pan0_deg: float = -10.0):
    scene = Scene(960, 540, hfov_deg=cfg.control.hfov_deg, seed=7)
    plant = Gimbal(tau=0.035, delay_frames=2)
    plant.pan = math.radians(pan0_deg)
    pipe = VisionPipeline(cfg)

    writer = None
    gif_frames = []
    rows = []
    dt = 1.0 / fps

    for i in range(int(duration * fps)):
        t = i * dt
        frame = scene.render(t, plant.pan, plant.tilt)
        res = pipe.step(frame, t)
        plant.step(dt, res.cmd.yaw_rate, res.cmd.pitch_rate)

        ax, _ = scene.objects[0].angles(t)
        rows.append({
            "t": t,
            "err": math.degrees(ax - plant.pan),
            "ex": res.cmd.ex_deg,
            "state": res.status.state.value,
            "id": res.status.track.track_id if res.status.track else -1,
            "yaw": res.cmd.yaw_rate,
            "proc": res.proc_ms,
            "jitter": res.status.stats.jitter_px if res.status.stats else 0.0,
            "det": len(res.detections),
        })

        if video_path or gif_every:
            vis = overlay.draw_result(frame, res, "err %+.2f deg" % math.degrees(ax - plant.pan))
            if video_path:
                if writer is None:
                    writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                             fps, (vis.shape[1], vis.shape[0]))
                writer.write(vis)
            if gif_every and i % gif_every == 0:
                gif_frames.append(cv2.cvtColor(cv2.resize(vis, (480, 270),
                                                          interpolation=cv2.INTER_AREA),
                                               cv2.COLOR_BGR2RGB))
    if writer is not None:
        writer.release()
    return rows, gif_frames


def metrics(rows) -> dict:
    lock_t = next((r["t"] for r in rows if r["state"] == "LOCKED"), None)
    measure = [r for r in rows if lock_t is not None and r["t"] >= lock_t + 1.0
               and not (OCCLUSION[0] <= r["t"] <= OCCLUSION[1])]
    errs = [abs(r["err"]) for r in measure]
    rms = float(np.sqrt(np.mean(np.square(errs)))) if errs else float("nan")

    settle = None
    if lock_t is not None:
        hold = 0
        for r in rows:
            if r["t"] < lock_t:
                continue
            hold = hold + 1 if abs(r["err"]) < 0.5 else 0
            if hold >= 18:
                settle = r["t"] - lock_t
                break

    reacq = None
    for r in rows:
        if r["t"] > OCCLUSION[1] and r["state"] == "LOCKED":
            reacq = r["t"] - OCCLUSION[1]
            break

    ids = [r["id"] for r in rows if r["id"] > 0]
    switches = sum(1 for a, b in zip(ids, ids[1:]) if a != b)

    lost_after_occ = any(r["state"] == "LOST" for r in rows
                         if OCCLUSION[0] <= r["t"] <= OCCLUSION[1] + 0.1)

    states = {}
    for r in rows:
        states[r["state"]] = states.get(r["state"], 0) + 1

    return {
        "lock_time_s": None if lock_t is None else round(lock_t, 3),
        "settle_time_s": None if settle is None else round(settle, 3),
        "rms_err_deg": None if not errs else round(rms, 3),
        "max_err_deg": None if not errs else round(max(errs), 3),
        "reacquire_s": None if reacq is None else round(reacq, 3),
        "lost_during_occlusion": bool(lost_after_occ),
        "id_switches": switches,
        "proc_ms_mean": round(float(np.mean([r["proc"] for r in rows])), 2),
        "proc_ms_p95": round(float(np.percentile([r["proc"] for r in rows], 95)), 2),
        "states": states,
    }


def write_gif(frames, path: str, duration_ms: int = 66) -> None:
    if not frames:
        return
    try:
        from PIL import Image
        imgs = [Image.fromarray(f) for f in frames]
        imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=duration_ms,
                     loop=0, optimize=True)
        print("动图:", path)
    except Exception as exc:
        print("gif 写入失败:", exc)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    ap.add_argument("--duration", type=float, default=12.0)
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    base = Config.load(args.config)

    if args.compare:
        variants = [
            ("kp12_too_hot", dict(kp=12.0, kd=0.08, ki=0.0)),
            ("kp6_tuned", dict(kp=6.0, kd=0.06, ki=0.0)),
            ("kp6_with_I", dict(kp=6.0, kd=0.06, ki=8.0)),
        ]
        series = []
        table = []
        for name, kv in variants:
            cfg = Config.load(args.config)
            for k, v in kv.items():
                setattr(cfg.control, k, v)
            rows, _ = simulate(cfg, args.duration, 60, None, 0)
            m = metrics(rows)
            table.append((name, m))
            color_map = {"kp12_too_hot": (60, 60, 220), "kp6_tuned": (60, 180, 60),
                         "kp6_with_I": (220, 120, 40)}
            series.append((name, [r["t"] for r in rows], [r["err"] for r in rows],
                           color_map.get(name, (120, 120, 120))))
            print("%-9s lock=%.2fs rms=%.3f max=%.3f reacq=%s sw=%d" % (
                name, m["lock_time_s"] or -1, m["rms_err_deg"] or -1,
                m["max_err_deg"] or -1, m["reacquire_s"], m["id_switches"]))
        line_chart(os.path.join(OUT, "control_compare.png"), series,
                   "Tracking error (deg) vs time", "time (s)", "error (deg)",
                   size=(960, 400))
        with open(os.path.join(OUT, "control_compare.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": n, **m} for n, m in table], f, ensure_ascii=False, indent=2)
        print("曲线:", os.path.join(OUT, "control_compare.png"))
        return

    rows, gif = simulate(base, args.duration, 60,
                         None if args.no_video else os.path.join(OUT, "sim_demo.mp4"),
                         gif_every=0 if args.no_video else 4)
    m = metrics(rows)
    m["params"] = {"kp": base.control.kp, "kd": base.control.kd, "ki": base.control.ki,
                   "lead_ms": base.control.lead_ms, "ff": base.control.ff_gain}
    with open(os.path.join(OUT, "sim_metrics.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    print(json.dumps(m, ensure_ascii=False, indent=2))

    line_chart(os.path.join(OUT, "sim_error.png"),
               [("angle error (deg)", [r["t"] for r in rows], [r["err"] for r in rows], (60, 120, 220))],
               "Closed-loop tracking error", "time (s)", "deg", size=(960, 360),
               refs=[(0.0, "zero"), (0.5, "settle band"), (-0.5, "")])
    print("曲线:", os.path.join(OUT, "sim_error.png"))
    if gif:
        write_gif(gif, os.path.join(OUT, "sim_demo.gif"))


if __name__ == "__main__":
    main()