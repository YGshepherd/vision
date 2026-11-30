#!/usr/bin/env bash
# 在 Linux / 香橙派上准备环境
#   ./setup_env.sh
#
# 关键事实：PyPI 上的 opencv-python 没有 aarch64 的 wheel，
# 所以香橙派上 pip install 通常拿到 "No matching distribution"——
# 这时正确做法是用 apt 装系统包（本脚本会自动尝试）。
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
ARCH=$(uname -m)

echo "平台: $(uname -s) $ARCH"
$PY --version

if $PY -c "import cv2, numpy" >/dev/null 2>&1; then
    echo "系统 Python 已有 cv2，直接用它（最省事）"
    $PY -c "import cv2, numpy, sys; print('cv2', cv2.__version__, '| numpy', numpy.__version__)"
    $PY -c "import serial" >/dev/null 2>&1 || echo "提示: 还缺 pyserial，串口功能要用：sudo apt install -y python3-serial"
    exit 0
fi

if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then
    echo "== aarch64：优先用 apt 装 OpenCV =="
    if command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update
        sudo apt-get install -y python3-opencv python3-numpy python3-serial python3-pil
        $PY -c "import cv2, numpy; print('cv2', cv2.__version__, '| numpy', numpy.__version__)"
        exit 0
    fi
    echo "没有 apt，请自行安装 OpenCV 后重试" >&2
    exit 1
fi

echo "== x86_64：建 venv 并 pip 安装 =="
$PY -m venv .venv
VPY=".venv/bin/python"
$VPY -m pip install -q --upgrade pip || true
if $VPY -m pip install -q numpy opencv-python pyserial pillow; then
    $VPY -c "import cv2, numpy, serial, PIL; print('cv2', cv2.__version__)"
else
    echo "pip 失败，退回离线 wheel 解包（不依赖 pip）"
    SITE=$($VPY -c "import site; print(site.getsitepackages()[0])")
    $VPY tools/fetch_deps.py --target "$SITE" numpy opencv-python pyserial pillow
    $VPY -c "import cv2, numpy, serial, PIL; print('cv2', cv2.__version__)"
fi

echo
echo "提示：普通用户读串口需要权限"
echo "  sudo usermod -aG dialout $USER   # 重新登录后生效"
echo "  ls /dev/ttyUSB* /dev/ttyACM* /dev/ttyS*"