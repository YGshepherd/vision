# ESP32-S3 中转：接线与联调

摄像头接电脑，电脑做视觉，控制帧经 **WiFi** 发给 ESP32-S3，ESP32-S3 转成 **UART** 发给 STM32F407。

```
┌────────┐   USB    ┌──────────────┐   WiFi/UDP   ┌───────────────┐  UART2  ┌──────────────┐
│ 摄像头 │ ───────> │   电脑(视觉)  │ ───────────> │  ESP32-S3     │ ──────> │ STM32F407    │
└────────┘          └──────────────┘ <─────────── │  中转板        │ <────── │ 云台/底盘     │
                                      $S 回传     └───────────────┘         └──────────────┘
```

**为什么摄像头不接 ESP32**：这块板子的 USB1/USB2 只有供电、没有数据线；而且
ESP32-S3 的 USB 主机不支持等时传输，多数免驱 UVC 摄像头本来也跑不起来。
所以摄像头留在电脑，ESP32 只当"无线的串口延长线"。
这条路数据量只有 **4.5 kB/s**，比传视频稳得多。

---

## 一、接线

### ESP32-S3 ↔ STM32F407（3 根线）

| ESP32-S3 丝印 | GPIO | 方向 | STM32F407 |
|---|---|---|---|
| **18**（RX2） | GPIO10 | ← | `TX`（如 PA9 / USART1_TX） |
| **19**（TX2） | GPIO11 | → | `RX`（如 PA10 / USART1_RX） |
| **40 / 41**（GND） | — | ↔ | `GND` |

- **必须交叉**：ESP32 的 TX 接 STM32 的 RX
- **必须共地**，否则串口全是乱码
- 115200 8N1，3.3V 直连，**不要接 5V**
- 若这两个脚在板上已被别的功能占用，改 `main/main.c` 顶部的
  `UART_TX_GPIO` / `UART_RX_GPIO` 两个宏即可，换任意空闲脚

### ⚠️ 不要用 UART0（丝印 36/37）

板载 **CH340 就挂在 UART0 上**（我们通过 COM8 和芯片握手成功证明了这一点）。
如果再把 STM32 的 TX 并到 36 脚，两个输出会直接对打。
UART2（18/19）是板子专门引出来的，没有冲突。

### 供电

- ESP32-S3 用 USB 供电即可（USB1/USB2 都能供 5V）
- 运行时不需要数据线；调试时插 CH340 那个口看日志
- STM32 用它自己的电源，**两边的 5V 不要对接**，只共地

---

## 二、烧固件

工程在 `firmware/esp32s3_bridge/`，标准 ESP-IDF 结构：

```powershell
cd firmware\esp32s3_bridge
idf.py set-target esp32s3
idf.py -p COM8 build flash monitor
```

串口是 **COM8**（USB-SERIAL CH340）。烧完按复位，日志里应该能看到：

```
I (xxx) bridge: ESP32-S3 视觉中转板启动
I (xxx) bridge: UART2 就绪：TX=GPIO11 RX=GPIO10 @115200
I (xxx) bridge: 热点已开启：SSID=CAR-VISION  密码=12345678  IP=192.168.4.1
I (xxx) bridge: UDP 就绪：5001 / 5002，回传 5003
I (xxx) bridge: $V 0  $G 0  转发STM32 0  回传电脑 0  丢弃 0
```

### WiFi 两种模式

默认 **自己开热点**（IP 固定 `192.168.4.1`，赛场上最省事，不依赖场地路由器）。

| 模式 | 电脑怎么连 | 说明 |
|---|---|---|
| **AP（默认）** | 连 `CAR-VISION` / `12345678` | IP 固定，最稳 |
| STA | 连电脑热点或路由器 | 改 `WIFI_USE_AP 0`，填 `STA_SSID`/`STA_PASS` 后重新烧录 |

> 用 AP 模式时，电脑连上去会短暂失去外网，不影响视觉运行。

---

## 三、电脑端怎么用

先连上 ESP32 的热点，确认能 ping 通：

```powershell
ping 192.168.4.1
```

### 跟踪模式（`$V`，50 Hz）

```powershell
run.cmd scripts\run_camera.py --net 192.168.4.1
```

### 打靶/画图（`$G`，100 Hz）

```powershell
run.cmd scripts\run_mission.py --mode target --net 192.168.4.1
run.cmd scripts\run_mission.py --mode circle --radius 80 --net 192.168.4.1
```

ESP32 日志里 `$V`/`$G` 计数会跟着涨，`转发STM32` 同步增长，说明转发正常。

### 端口约定

| 端口 | 方向 | 内容 |
|---|---|---|
| **5001** | 电脑 → ESP32 | `$V` 跟踪帧 |
| **5002** | 电脑 → ESP32 | `$G` 打靶绘图帧 |
| **5003** | ESP32 → 电脑 | `$S` 实际角度回传（可选，标定延时用） |

---

## 四、没有硬件也能先测

仓库里带了一个**软件模拟的中转板**：

```powershell
# 终端 1
run.cmd scripts\mock_esp32.py

# 终端 2
run.cmd scripts\run_mission.py --mode target --net 127.0.0.1
run.cmd scripts\run_camera.py --net 127.0.0.1
```

`http://127.0.0.1:8080/status` 能看到收了多少帧。
自动化测试：`run.cmd scripts\test_wifi.py`

---

## 五、故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 电脑连不上热点 | 密码短于 8 位会自动变开放网络 | 日志里看实际模式 |
| `ping` 不通 | 电脑还连在别的 WiFi 上 | 断开其它网络，或改用 STA 模式 |
| UDP 发出去但 ESP32 收不到 | 电脑防火墙拦了 | 允许 Python 通过专用网络 |
| ESP32 收到但 STM32 没反应 | TX/RX 没交叉、没共地 | 交换两根线试试 |
| STM32 收到乱码 | 波特率不是 115200 | 两边统一 |
| 每 2 秒日志里 `丢弃` 在涨 | 收到的不是 `$...*..` 格式的帧 | 检查是否误连了别的程序 |
| 激光一直亮 | STM32 没实现"200 ms 无帧就停" | **必须补上**，这是判负项 |

> 安全性靠 STM32 侧的超时：ESP32 掉线时不会主动发"停"指令，
> STM32 必须自己做到 200 ms 收不到有效帧就停转 + 关激光。