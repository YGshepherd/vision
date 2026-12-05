"""在板子上生成 config/board.json：把相机参数改成本机可用的值。

default.json 里是 Windows 的取值（index=1、MSMF、log2 曝光），
板子上必须用 index=0、640x480、自动曝光。
"""
import collections
import json

src = "/opt/vision/config/default.json"
dst = "/opt/vision/config/board.json"

with open(src, encoding="utf-8") as f:
    d = json.load(f, object_pairs_hook=collections.OrderedDict)

cam = d["camera"]
cam["index"] = 0
cam["width"] = 640
cam["height"] = 480
cam["backend"] = "v4l2"
cam["lock_exposure"] = False
cam["exposure"] = None
cam["lock_white_balance"] = False

with open(dst, "w", encoding="utf-8") as f:
    json.dump(d, f, indent=2, ensure_ascii=False)

print("已写入", dst)
print(json.dumps(cam, indent=2, ensure_ascii=False))