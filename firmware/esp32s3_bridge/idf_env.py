"""不依赖 export.bat 的 ESP-IDF 启动器（Windows）。

为什么需要它：
    ESP-IDF 是用 git 拉下来的，`.bat` 文件全是 **LF 换行**，
    而 CMD.EXE 只认 CRLF——直接 call export.bat 会报
    "The system cannot find the batch label specified - __error_missing_requirements"。
    VS Code 的 ESP-IDF 插件不走 .bat，所以插件里能编译，命令行里不能。

    这个脚本用 Python 直接把环境变量配好，再调 idf.py，绕开所有 .bat。

用法（等价于 idf.py，只是要先过这个脚本）：

    build.cmd --version
    build.cmd set-target esp32s3
    build.cmd -p COM8 build flash monitor

换机器只需要改下面 IDF_PATH / TOOLS_PATH / PYTHON_ENV 三行。
"""
from __future__ import annotations

import os
import subprocess
import sys

# ---------------- 本机路径（换机器只改这里） ----------------
IDF_PATH = r"E:\ESP32\ESP-IDF\v6.1\esp-idf"
TOOLS_PATH = r"E:\ESP32\ESP-IDF\v6.1\Tools"
PYTHON_ENV = os.path.join(TOOLS_PATH, r"python\v6.1\venv")

# 这些工具在 Tools\<名字>\<版本号>\ 下，版本号每次升级会变，所以动态找
TOOL_SPECS = [
    ("xtensa-esp-elf", [r"xtensa-esp-elf\bin"]),
    ("riscv32-esp-elf", [r"riscv32-esp-elf\bin"]),
    ("cmake", ["bin"]),
    ("ninja", [""]),
    ("idf-exe", [""]),
    ("ccache", [""]),
    ("esp-rom-elfs", [""]),
]


def _which_version(tool_dir: str) -> str | None:
    """取 <Tools>/<tool>/ 下唯一（或最新）的版本子目录名。"""
    if not os.path.isdir(tool_dir):
        return None
    vers = sorted(d for d in os.listdir(tool_dir)
                  if os.path.isdir(os.path.join(tool_dir, d)))
    return vers[-1] if vers else None


def _idf_version() -> str:
    """ESP-IDF 版本号（形如 v6.1）。

    idf.py 的组件管理器要用它比较版本，缺了会直接抛 TypeError:
    expected string or bytes-like object, got 'NoneType'。
    export.bat 本来会设好，我们绕开了它，就得自己补。
    """
    try:
        out = subprocess.check_output(
            ["git", "-C", IDF_PATH, "describe", "--tags"],
            stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        if out:
            return out
    except Exception:
        pass
    p = os.path.join(IDF_PATH, "version.txt")
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as f:
            v = f.read().strip()
        if v:
            return v
    return "v6.1"


def _semver(v: str) -> str:
    """把 v6.1 / v6.1-dirty / 6.1 统一成三段式 6.1.0。

    组件管理器用的是 semver，`v6.1` 会被判成"缺少数字段"，
    必须补上 patch 位。
    """
    v = v.strip()
    if v.startswith("v") or v.startswith("V"):
        v = v[1:]
    v = v.split("-")[0].split("+")[0]
    parts = [p for p in v.split(".") if p.isdigit()]
    while len(parts) < 3:
        parts.append("0")
    return ".".join(parts[:3])


def build_env() -> dict:
    env = dict(os.environ)

    # 关键几项：IDF 靠它们定位 python 环境、工具和版本
    env["IDF_PATH"] = IDF_PATH
    env["IDF_TOOLS_PATH"] = TOOLS_PATH
    env["IDF_PYTHON_ENV_PATH"] = PYTHON_ENV
    env["ESP_IDF_VERSION"] = _semver(_idf_version())

    # 生成 gdbinit 需要它；缺了只是 CMake 警告，但日志会很吵
    rom_elfs = os.path.join(TOOLS_PATH, "esp-rom-elfs")
    ver = _which_version(rom_elfs)
    if ver:
        env["ESP_ROM_ELF_DIR"] = os.path.join(rom_elfs, ver)

    parts = [os.path.join(PYTHON_ENV, "Scripts"), PYTHON_ENV]
    for name, subdirs in TOOL_SPECS:
        base = os.path.join(TOOLS_PATH, name)
        ver = _which_version(base)
        if ver is None:
            continue
        for sub in subdirs:
            p = os.path.join(base, ver, sub) if sub else os.path.join(base, ver)
            if os.path.isdir(p):
                parts.append(p)

    env["PATH"] = os.pathsep.join(parts) + os.pathsep + env.get("PATH", "")
    return env


def main() -> int:
    idf_py = os.path.join(IDF_PATH, "tools", "idf.py")
    if not os.path.isfile(idf_py):
        print("[错误] 找不到 %s，请检查 IDF_PATH" % idf_py)
        return 1
    if not os.path.isdir(PYTHON_ENV):
        print("[错误] 找不到 Python 环境 %s" % PYTHON_ENV)
        print("       用 VS Code 的 ESP-IDF 插件装一次工具链即可")
        return 1

    py = os.path.join(PYTHON_ENV, "Scripts", "python.exe")
    env = build_env()
    try:
        return subprocess.call([py, idf_py] + sys.argv[1:], env=env,
                               cwd=os.getcwd())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())