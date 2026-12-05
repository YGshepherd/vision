#!/bin/sh
# 在 DR1 板子上运行：首次安装 OpenCV + 部署工程
#
#   mount /dev/sda1 /mnt/usb
#   sh /mnt/usb/install_on_board.sh
#
# 前提：U 盘（FAT32）里是 out/board_pkg 的那几个文件。

set -e
USB="${USB:-/mnt/usb}"

echo "== 0) 检查 U 盘 =="
if [ ! -d "$USB/libs" ]; then
    echo "[x] 找不到 $USB/libs，先 mount /dev/sda1 /mnt/usb"
    exit 1
fi

echo "== 1) 装 C++ 运行库（板子上没有 libstdc++，OpenCV 必须要） =="
cp "$USB/libs/libstdc++.so.6.0.22" /usr/lib/
ln -sf libstdc++.so.6.0.22 /usr/lib/libstdc++.so.6
cp "$USB/libs/libgcc_s.so.1" /usr/lib/
chmod 755 /usr/lib/libstdc++.so.6.0.22 /usr/lib/libgcc_s.so.1
echo "    libstdc++ -> $(ls -l /usr/lib/libstdc++.so.6 | awk '{print $NF}')"

echo "== 2) 装 OpenCV（离线 wheel） =="
WHEEL=$(ls "$USB"/opencv_python_headless-*.whl 2>/dev/null | head -1)
if [ -z "$WHEEL" ]; then
    echo "[x] U 盘里没有 opencv wheel"
    exit 1
fi
pip3 install --no-index --no-deps "$WHEEL"

echo "== 3) 解压工程到 /opt/vision =="
mkdir -p /opt/vision
tar -xzf "$USB/vision.tar.gz" -C /opt/vision --strip-components=1

echo "== 4) 自检 =="
python3 - <<'PY'
import sys
print("python", sys.version.split()[0])
import numpy
print("numpy", numpy.__version__)
import cv2
print("opencv", cv2.__version__)
PY

echo
echo "完成。下一步："
echo "  cd /opt/vision && python3 scripts/selftest.py"
echo "  python3 -c \"import cv2; c=cv2.VideoCapture(0); print(c.isOpened())\""