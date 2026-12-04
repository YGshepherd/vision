"""改配置参数的命令行工具（不用手动编辑 JSON）。

    # 看
    run.cmd scripts\\config_set.py --list                 # 列出所有可改的键
    run.cmd scripts\\config_set.py --get paper            # 看整段
    run.cmd scripts\\config_set.py --get paper.dark_thresh

    # 改
    run.cmd scripts\\config_set.py paper.dark_thresh 70
    run.cmd scripts\\config_set.py paper.aspect_tol 0.22
    run.cmd scripts\\config_set.py camera.flip hv

为什么要有它：
    赛场上改参数最怕手滑——少个逗号、多一层缩进，整个配置就废了，
    而且现场根本没时间排查 JSON 语法。这个工具按原类型解析、只改一个键、
    写回前先校验路径存在，改完还会打印"旧值 → 新值"。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.join(ROOT, "config", "default.json")

# 需要 import vision.config 去查"新字段的默认值"，所以必须把工程根加进路径
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)          # 原子替换：写一半断电也不会留下坏文件


def _walk(data: dict, dotted: str):
    node = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    return node


def _default_for(dotted: str):
    """配置文件里没有、但代码里有默认值的键（新加的字段常见这种）。

    返回 (是否存在, 默认值)。存在就允许直接 set，不用手改 JSON。
    这里直接按文件路径加载 vision/config.py，不走 `import vision`——
    否则为了查一个默认值会把 cv2、numpy 全拉起来，没装 OpenCV 的机器就改不了配置了。
    """
    try:
        import importlib.util
        path = os.path.join(ROOT, "vision", "config.py")
        spec = importlib.util.spec_from_file_location("_vision_config_only", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return True, _walk(mod.Config().to_dict(), dotted)
    except Exception:
        return False, None


def _set_path(data: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    node = data
    for p in parts[:-1]:
        if p not in node or not isinstance(node[p], dict):
            node[p] = {}
        node = node[p]
    node[parts[-1]] = value


def _coerce(old, text: str):
    """按旧值的类型解析，避免把 70 写成 "70"、把 True 写成 "True"。"""
    if isinstance(old, bool):
        low = text.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
        raise ValueError("要布尔值，可用 true/false")
    if isinstance(old, int) and not isinstance(old, bool):
        return int(float(text))
    if isinstance(old, float):
        return float(text)
    if isinstance(old, list):
        raise ValueError("这是列表（如颜色区间），请直接编辑 JSON")
    return text


def _leaves(node, prefix=""):
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            out.extend(_leaves(v, "%s.%s" % (prefix, k) if prefix else k))
    elif isinstance(node, list):
        out.append((prefix, "list"))
    else:
        out.append((prefix, type(node).__name__))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("key", nargs="?", help="形如 paper.dark_thresh")
    ap.add_argument("value", nargs="?", help="新值；不给就是查看")
    ap.add_argument("--get", metavar="KEY", default=None, help="只查看")
    ap.add_argument("--list", action="store_true", help="列出所有可改的键")
    ap.add_argument("--config", default=DEFAULT)
    args = ap.parse_args()

    path = args.config if os.path.isabs(args.config) else os.path.join(ROOT, args.config)
    if not os.path.exists(path):
        print("找不到配置文件：%s" % path)
        return 1
    data = _load(path)

    if args.list:
        for k, t in _leaves(data):
            try:
                v = _walk(data, k)
            except KeyError:
                v = "?"
            print("%-34s %-8s %s" % (k, t, json.dumps(v, ensure_ascii=False)))
        return 0

    key = args.get or args.key
    if not key:
        print("用法：config_set.py <键> [新值]    或  --get <键>  /  --list")
        return 1

    try:
        old = _walk(data, key)
    except KeyError:
        has_def, defval = _default_for(key)
        if not has_def:
            print("配置里没有这个键：%s" % key)
            near = [k for k, _ in _leaves(data) if key.split(".")[-1] in k]
            if near:
                print("是不是想改：%s" % ", ".join(near[:5]))
            return 1
        old = defval
        print("（配置文件里还没有 %s，用代码默认值 %s）"
              % (key, json.dumps(old, ensure_ascii=False)))

    if args.get is not None or args.value is None:
        print(json.dumps(old, ensure_ascii=False))
        return 0

    try:
        new = _coerce(old, args.value)
    except ValueError as exc:
        print("值不合法：%s" % exc)
        return 1

    if new == old:
        print("%s 已经是 %s，未改动" % (key, json.dumps(old, ensure_ascii=False)))
        return 0

    # 按点号路径写回（中间层缺了就补出来）
    _set_path(data, key, new)
    _save(path, data)
    print("%s: %s → %s" % (key,
                           json.dumps(old, ensure_ascii=False),
                           json.dumps(new, ensure_ascii=False)))
    print("已写入 %s" % os.path.relpath(path, ROOT))
    if "paper" in key:
        run = "./run.sh" if sys.platform.startswith("linux") else "run.cmd"
        print("验证：%s scripts/test_paper.py   （黑框类参数）" % run)
    return 0


if __name__ == "__main__":
    sys.exit(main())