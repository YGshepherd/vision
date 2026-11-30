"""直接从 PyPI 下载 wheel 并解压到指定目录（不依赖 pip）。

用途：pip 被网络/沙箱拦住时，仍能把依赖装进 venv 或 .pydeps。

    python tools/fetch_deps.py opencv-python pyserial pillow
    python tools/fetch_deps.py --target .venv\\Lib\\site-packages numpy opencv-python

只负责"解包"，不处理依赖树；所以列表里要自己把依赖写全（numpy 等）。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import platform
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TARGET = os.path.join(ROOT, ".pydeps")


def _tags(filename: str):
    """numpy-2.3.5-cp314-cp314-win_amd64.whl -> (cp314, cp314, win_amd64)"""
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return None, None, None
    return parts[-3], parts[-2], parts[-1]


def _platform_ok(plat: str) -> bool:
    """按当前机器筛选 wheel 的平台标签（Windows / Linux x86_64 / Linux aarch64 / macOS）。"""
    if plat == "any":
        return True
    machine = platform.machine().lower()
    arm = machine in ("aarch64", "arm64")
    if sys.platform.startswith("win"):
        return plat == "win_amd64"
    if sys.platform == "darwin":
        return plat.startswith("macosx") and ("arm64" in plat) == arm
    if sys.platform.startswith("linux"):
        if not (plat.startswith("manylinux") or plat.startswith("linux_")):
            return False
        return ("aarch64" in plat) == arm
    return False


def _compatible(filename: str) -> bool:
    py, abi, plat = _tags(filename)
    if py is None:
        return False
    if not _platform_ok(plat):
        return False
    if abi == "abi3":
        return True
    if abi == "none":
        # 形如 py2.py3 的复合标签要拆开看
        return any(t.startswith("py3") or t.startswith("cp3") for t in py.split("."))
    # 纯 cpXY 扩展：必须和当前解释器同一个小版本
    return abi == "cp%d%d" % sys.version_info[:2]


def best_wheel(pkg: str, prefer_gui: bool = True):
    url = "https://pypi.org/pypi/%s/json" % pkg
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = json.load(resp)
    version = data["info"]["version"]
    cands = [f for f in data["urls"]
             if f["filename"].endswith(".whl") and _compatible(f["filename"])]
    if not cands:
        raise SystemExit("没有适配当前 Python %d.%d 的 wheel：%s %s"
                         % (sys.version_info[0], sys.version_info[1], pkg, version))
    # 通用包优先（none-any），否则取第一个
    cands.sort(key=lambda f: (0 if f["filename"].endswith("none-any.whl") else 1,
                              len(f["filename"])))
    return version, cands[0]


def install(pkg: str, target: str) -> None:
    version, f = best_wheel(pkg)
    print("下载 %s %s -> %s" % (pkg, version, f["filename"]))
    with urllib.request.urlopen(f["url"], timeout=300) as resp:
        blob = resp.read()
    print("  %.1f MB" % (len(blob) / 1048576.0))
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        zf.extractall(target)
    print("  解压到", target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default=DEFAULT_TARGET)
    ap.add_argument("packages", nargs="+")
    args = ap.parse_args()
    target = os.path.abspath(args.target)
    for p in args.packages:
        install(p, target)
    return 0


if __name__ == "__main__":
    sys.exit(main())