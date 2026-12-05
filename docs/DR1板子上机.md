# DR1（TLDR1-MiniEVM）上机记录

> 2026-12-05。目标：把视觉跑在这块板上，替代烧掉的香橙派。
> 结论：**视觉全部跑通**；卡在"板子怎么和 F407 通信"（板子没有 CH340 驱动）。

---

## 1. 板子是什么

| 项 | 值 |
|---|---|
| 型号 | 创龙 **TLDR1-MiniEVM**，核心板 `DR1M90EG400`（安路 FPGA SoC） |
| CPU | 2× Cortex-A35（`CPU part 0xd04`），aarch64 |
| 内核 | **Linux 6.1.111-rt42 PREEMPT_RT** |
| 内存 | 1 GB |
| 存储 | eMMC 28 GB + Micro SD；boot 分区 126 MB |
| 系统 | **Buildroot 2022.02.6**（glibc 2.25） |
| Python | 3.10.7，自带 numpy 1.21.2、pyserial 3.5 |
| 硬件驱动 | 只有 `8188eu.ko` 一个模块，其余全编进内核 |

## 2. 启动：拨码必须是 111

板上 `SW1` 三位拨码（丝印有对照表）：

| 模式 | 1 2 3 |
|---|---|
| JTAG | 0 0 0 ← **出厂就是这个，表现为只吐同步字符、不启动** |
| **eMMC** | **1 1 1** ← 正式运行用这个 |
| Micro SD | 0 1 1 |

> 踩过的坑：拨码 000 时串口会输出一串相同的字符（`1`、`11`、`111`…），
> 看起来像波特率不对，其实是 BootROM 在等下载工具。

## 3. 调试串口

- 接 `DEBUG UART1`（micro-USB），**不是** `POWER IN/USB OTG`（USB-C）
- CH340，**115200 8N1**
- Windows 上每次拔插 COM 号会变，用 `tools/board.py` 自动找

⚠️ **这块板子的 debug 串口接触不良**：一天里掉了十几次，每次都要拔插。
怀疑是板座或线的问题，建议换一根好线并固定。

## 4. 装 OpenCV（pip 不可用！）

```sh
# ❌ 这样会挂：pip 内部调用 lsb_release，Buildroot 上返回非 0
pip3 install opencv_python_headless-*.whl

# ✅ 直接解压 wheel（wheel 就是 zip）
python3 -m zipfile -e opencv_python_headless-4.14.0.94-cp37-abi3-manylinux2014_aarch64.whl \
                   /usr/lib/python3.10/site-packages
```

**还要补 C++ 运行库**（板子上没有 libstdc++）：

```sh
# 取自 Debian 9 arm64（glibc 2.24，板子是 2.25，兼容）
cp libstdc++.so.6.0.22 /usr/lib/
ln -sf libstdc++.so.6.0.22 /usr/lib/libstdc++.so.6
cp libgcc_s.so.1 /usr/lib/
```

需要的文件都在 `out/board_pkg/`，用 U 盘拷进去（板子的 usb-storage 是内置的，vfat 支持）。

## 5. 实测性能

| 项 | 结果 |
|---|---|
| 摄像头 | `UNIQUESKY_CAR_CAMERA`，640×480 MJPG，**29.9 fps** |
| `detect_paper` | **60.3 ms/次**（约 16 fps） |
| 检出效果 | 四角点准确贴胶布内沿，score 106.6，重投影 0.0 mm |

比赛只需要标定时看一次（60 s 预算），**性能有两个数量级余量**。

## 6. 工具

| 工具 | 用途 |
|---|---|
| `tools/board.py` | 自动找 CH340、执行命令、送 .py 脚本过去跑；带掉线重连 |
| `tools/capture_frame.py` | 从板子抓一帧，base64 走串口传回电脑存 JPEG（约 7 s） |

```sh
python tools/board.py --cmd "lsusb"
python tools/board.py --script-file out/board_bench.py
python tools/capture_frame.py --out out/frame.jpg
```

## 7. 致命问题：板子没有 CH340 驱动

板子内核的 usb-serial 子驱动里**没有 `ch341`**（也没有 cp210x / ftdi_sio / pl2303）：

```
/sys/bus/usb-serial/drivers/  →  generic  option  ...（无 ch341）
```

用通用驱动强绑能出 `/dev/ttyUSB0`，但**波特率设不进去**：

```sh
echo 1a86 7523 > /sys/bus/usb-serial/drivers/generic/new_id
```

实测：请求 9600 / 115200 / 921600，读到的**乱码完全一样**——说明 CH340 停在某个固定速率上。

**对照验证**（同一根 USB-TTL 插到 Windows）：

```
$S,2956,0,0,0,6,0,41*44
$S,2957,0,0,0,6,0,41*45
```

→ F407 和 USB-TTL 都正常，**问题 100% 在板子的驱动**。

## 8. 和 F407 通信的三条路

### ① ESP32-S3 当 USB-CDC 桥（推荐）

```
F407 ──UART──> ESP32-S3 ──USB CDC──> Hub ──> DR1 → /dev/ttyACM0
```

板子内核有 `cdc_acm`，标准类设备免驱、也没有波特率问题。
ESP-IDF 环境和工程骨架已有（`esp32/` 阶段 1 能编译），工作量约半天。

### ② CAN 总线（长期最优）

板子 `can0/can1`（CAN-FD），F407 的 `CAN1`（PA11/PA12）已在驱动云台电机。
可以挂在同一条总线上，但要改两边协议，约一天。

### ③ 给板子编 `ch341.ko`

要 Ubuntu + 1.4 GB SDK 交叉编译，内核版本/配置必须完全对上，半天到一天且可能白干。

## 9. 已经排除的方案

| 方案 | 为什么不行 |
|---|---|
| F407 做 USB CDC 设备 | **PA11/PA12 已被 CAN1 占用**（`.ioc` 里 `PA11=CAN1_RX`），要改硬件 |
| 板子当 USB 设备 | 设备树 `dr_mode = host` 固定，且没有 UDC |
| 板子 Type-C 接 F407 的 USB | 两边都是主机，USB 必须一主一从 |
| 用 40 针排针接 UART | EXPORT1/2 是 **FPGA（PL）I/O**，不是 PS UART |
| 板子插 WiFi 网卡 | 内核有 `rtl8188eu`，但**没有网卡硬件** |
| 板子接网线 | 现场没有网线；有网线就能直接 SSH |

## 10. 明天的最短路径

1. **换一根好的 micro-USB 线**，固定好，别再碰（今天所有卡点都源于此）
2. 确认拨码 **111**、上电、能进 shell
3. 走 ①：写 ESP32-S3 的 UART↔USB-CDC 转发固件，插到 Hub 上
4. 板子上 `ls /dev/ttyACM*` 出现后，跑：
   ```sh
   cd /opt/vision
   python3 scripts/jog.py --serial /dev/ttyACM0 --sweep 8 --cycles 2
   python3 scripts/run_mission.py --auto --mode target --serial /dev/ttyACM0
   ```
5. 补激光模块（之前测过：控制脚 3.3 V 正常、模块直连 5 V 不亮 → 模块坏了）
6. 复测俯仰轴（`$G` 驱动时 pitch 不动，下位机自己调试正常）

## 11. 待办清单

- [ ] 换 debug 串口线并固定
- [ ] ESP32-S3 CDC 桥固件
- [ ] 板子上验 `/dev/ttyACM0` 收发 `$G`/`$S`
- [ ] 换激光模块
- [ ] 俯仰轴复测
- [ ] 激光同轴标定（`calibrate.py laser`，一直没做，误差 10~30 mm 量级）
- [ ] 摄像头曝光锁定（现在画面偏亮）