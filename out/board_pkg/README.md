# DR1 板子首次部署包

这批文件是把工程装到 **TLDR1-MiniEVM（安路 DR1M90）** 上用的，全部离线，不需要网络。

| 文件 | 大小 | 作用 |
|---|---|---|
| `opencv_python_headless-4.14.0.94-...manylinux2014_aarch64.whl` | 33.8 MB | OpenCV（glibc 2.17 兼容版，板子是 2.25，能跑） |
| `libs/libstdc++.so.6.0.22` | 1.5 MB | **板子上没这个库**，OpenCV 必须要。来自 Debian 9 arm64（glibc 2.24） |
| `libs/libgcc_s.so.1` | 72 KB | 同上，配套的 GCC 运行库 |
| `vision.tar.gz` | 0.2 MB | 我们的工程（不含 .venv / out / build） |
| `install_on_board.sh` | — | 一键安装脚本 |

## 板子现状（已确认）

```
CPU      2× Cortex-A35 (aarch64)
内核     Linux 6.1.111 PREEMPT_RT
内存     1 GB
存储     eMMC 28 GB（空闲 23 GB）
Python   3.10.7 ✅
numpy    1.21.2 ✅
pyserial 3.5  ✅
OpenCV   ❌（这个包要装的）
libstdc++❌（这个包要补的）
摄像头   /dev/video0 已认到 ✅（UNIQUESKY_CAR_CAMERA）
网络     无（所以走 U 盘）
```

## 用法

### 1. 准备 U 盘

把本目录**整个**拷到 U 盘根目录，U 盘格式化成 **FAT32**。

### 2. 插到板子的 USB 口

板子上有两个 `USB HOST` 口（CON5/CON6），随便一个。

### 3. 在板子的串口终端里执行

```sh
mkdir -p /mnt/usb
mount /dev/sda1 /mnt/usb
sh /mnt/usb/install_on_board.sh
```

如果 `/dev/sda1` 不对，先 `ls /dev/sd*` 或 `blkid` 看一眼。

### 4. 验证

```sh
python3 -c "import cv2; print(cv2.__version__)"      # 期望 4.14.0
cd /opt/vision && python3 scripts/selftest.py        # 期望 8/8
```

## 如果 import cv2 报错

多半是还缺别的系统库。在板子上跑：

```sh
python3 -c "import cv2" 2>&1
```

看它说缺哪个 `.so`，再决定要不要补。headless 版已经避开了 libGL / libgtk 这些 GUI 依赖，
理论上只差 libstdc++。

## 为什么不用 pip 在线装

板子没有网线，也没有 WiFi 模块（`rtl8188eu` 驱动在，但没有硬件）。
后面接上网线后就可以直接 `pip3 install` 了，这个包只是应急。