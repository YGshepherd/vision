"""用录像文件调参（现场拍一段，回去反复跑，比举着实物调快 20 倍）。

    python scripts/run_video.py out/track.mp4 --save out/result.mp4
"""
from __future__ import annotations

import argparse
import os
import sys

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config, VisionPipeline  # noqa: E402
from vision import overlay                 # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "default.json"))
    ap.add_argument("--save", default=None)
    ap.add_argument("--no-show", action="store_true")
    args = ap.parse_args()

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        print("打不开视频：", args.video)
        return 1
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cfg = Config.load(args.config)
    pipe = VisionPipeline(cfg)
    writer = None
    states = {}
    n = 0
    show = not args.no_show
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = n / fps
            res = pipe.step(frame, t)
            states[res.status.state.value] = states.get(res.status.state.value, 0) + 1
            vis = overlay.draw_result(frame, res)
            if args.save:
                if writer is None:
                    writer = cv2.VideoWriter(args.save, cv2.VideoWriter_fourcc(*"mp4v"),
                                             fps, (vis.shape[1], vis.shape[0]))
                writer.write(vis)
            if show:
                try:
                    cv2.imshow("vision", vis)
                    if (cv2.waitKey(1) & 0xFF) in (27, ord("q")):
                        break
                except cv2.error:
                    print("当前 OpenCV 不支持窗口显示（headless 版），请加 --no-show 或 --save")
                    show = False
            n += 1
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass

    st = pipe.latency.stats()
    print("帧数 %d  fps %.1f  单帧 mean %.2fms p95 %.2fms" % (n, n / max(1e-6, n / fps), st["mean"], st["p95"]))
    print("状态分布：", states)
    return 0


if __name__ == "__main__":
    sys.exit(main())