"""分别验证 yaw / pitch 两个轴：发指令后看 $S 的实测角跟不跟。"""
import sys
import time

sys.path.insert(0, "/opt/vision")

import serial

from vision.gcode import encode_g
from vision.protocol import decode_s

s = serial.Serial("/dev/ttyACM0", 115200, timeout=0.05)
time.sleep(0.3)
s.reset_input_buffer()

latest = {"yaw": 0.0, "pitch": 0.0}


def pump():
    d = s.read(4096)
    if not d:
        return
    for line in d.decode("utf-8", "replace").splitlines():
        f = decode_s(line.strip())
        if f:
            latest["yaw"] = f["yaw"]
            latest["pitch"] = f["pitch"]


def hold(yaw_deg, pitch_deg, secs=1.5, mode=1):
    """发同一个目标角，保持 secs，返回期间的实测角样本。"""
    samples = []
    t0 = time.time()
    seq = 0
    while time.time() - t0 < secs:
        s.write(encode_g(seq, mode, yaw_deg, pitch_deg, False))
        seq += 1
        pump()
        samples.append((latest["yaw"], latest["pitch"]))
        time.sleep(0.01)
    return samples


def report(name, samples, axis):
    idx = 0 if axis == "yaw" else 1
    vals = [v[idx] for v in samples]
    if not vals:
        print("%s: 没采到样本" % name)
        return
    # 取后半段（已到位）
    tail = vals[len(vals) // 2:]
    print("%-22s 末段实测: min %7.2f  max %7.2f  末值 %7.2f"
          % (name, min(tail), max(tail), tail[-1]))


print("=== yaw 轴 ===")
report("yaw 0", hold(0.0, 0.0), "yaw")
report("yaw +10", hold(10.0, 0.0), "yaw")
report("yaw -10", hold(-10.0, 0.0), "yaw")
report("yaw 回 0", hold(0.0, 0.0), "yaw")

print("\n=== pitch 轴 ===")
report("pitch 0", hold(0.0, 0.0), "pitch")
report("pitch +10", hold(0.0, 10.0), "pitch")
report("pitch -10", hold(0.0, -10.0), "pitch")
report("pitch 回 0", hold(0.0, 0.0), "pitch")

# 收尾：回中、关激光
for i in range(30):
    s.write(encode_g(i, 1, 0.0, 0.0, False))
    time.sleep(0.01)
s.close()
print("\n完成（已回中）")