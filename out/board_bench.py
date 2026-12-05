"""在板子上测：抓帧速度 + 找纸耗时（把工具送到板子跑）。"""
import sys
import time

sys.path.insert(0, "/opt/vision")

import cv2
import numpy as np

from vision.config import Config
from vision.paper import detect_paper

cfg = Config.load("/opt/vision/config/default.json")
cap = cv2.VideoCapture(0)
cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
cap.set(3, 640)
cap.set(4, 480)
print("camera open:", cap.isOpened())

# 预热
for _ in range(5):
    cap.read()

# 抓帧耗时
t0 = time.time()
n = 20
for _ in range(n):
    ok, frame = cap.read()
dt = time.time() - t0
print("抓帧 %d 张耗时 %.2f s  => %.1f fps" % (n, dt, n / dt))

# 找纸耗时
ok, frame = cap.read()
print("frame:", ok, None if not ok else frame.shape)
if ok:
    t0 = time.time()
    for _ in range(5):
        calib, info = detect_paper(frame, cfg.paper)
    dt = time.time() - t0
    print("找纸 5 次耗时 %.3f s  => %.1f ms/次" % (dt, dt / 5 * 1000))
    print("结果:", info.get("reason"), "score=", info.get("score"),
          "area=", info.get("area_ratio"))
    if calib is not None:
        print("角点:", [[round(float(c[0]), 1), round(float(c[1]), 1)]
                        for c in calib.corners])
cap.release()