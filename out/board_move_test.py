"""在板子上让云台动起来，并用 $S 的 yaw 观测是否真的动了。"""
import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.gcode import encode_g
from vision.protocol import decode_s

s = serial.Serial("/dev/ttyACM0", 115200, timeout=0.1)
time.sleep(0.3)
s.reset_input_buffer()

latest = {"yaw": None}


def pump():
    """读走串口数据，更新最新 yaw。"""
    d = s.read(4096)
    if not d:
        return
    for line in d.decode("utf-8", "replace").splitlines():
        f = decode_s(line.strip())
        if f:
            latest["yaw"] = f["yaw"]


print("动作：0° → 15° 用 2 秒，停 2 秒，再回 0°")
seq = 0
yaws = []

# 阶段 1：转到 15°
t0 = time.time()
while time.time() - t0 < 2.0:
    yaw = 15.0 * (time.time() - t0) / 2.0
    s.write(encode_g(seq, 1, yaw, 0.0, False)); seq += 1
    pump()
    time.sleep(0.01)

# 阶段 2：保持 2 秒，采样 yaw
t0 = time.time()
while time.time() - t0 < 2.0:
    s.write(encode_g(seq, 1, 15.0, 0.0, False)); seq += 1
    pump()
    if latest["yaw"] is not None:
        yaws.append(latest["yaw"])
    time.sleep(0.01)

# 阶段 3：回零
t0 = time.time()
while time.time() - t0 < 2.0:
    yaw = 15.0 * (1 - (time.time() - t0) / 2.0)
    s.write(encode_g(seq, 1, yaw, 0.0, False)); seq += 1
    pump()
    time.sleep(0.01)

# 尾巴：保持零位，防超时
for _ in range(30):
    s.write(encode_g(seq, 1, 0.0, 0.0, False)); seq += 1
    time.sleep(0.01)

s.close()
print("共发 %d 帧" % seq)
if yaws:
    print("保持阶段采样到 yaw: 最小 %.2f  最大 %.2f  末值 %.2f" %
          (min(yaws), max(yaws), yaws[-1]))
    if abs(max(yaws)) > 3.0:
        print("=> 云台确实动了，yaw 跟到了 %.2f 度" % max(yaws))
    else:
        print("=> yaw 一直接近 0，云台没动（按键模式不匹配？）")
else:
    print("=> 保持阶段没采到 $S 帧")