# ESP32-S3 串口桥：UART ↔ USB CDC

把这个固件烧到 ESP32-S3 上，它就变成一个**标准的 USB-CDC 串口设备**，用来连接
DR1 板子和 F407 下位机。

## 为什么需要它

DR1 板子的内核里**没有 `ch341` 驱动**，普通 USB-TTL（CH340）在上面波特率设不进去，
读出来全是乱码。但板子内核自带 **`cdc_acm`** 驱动，标准 CDC 类设备是免驱的。

ESP32-S3 的 USB-Serial-JTAG 外设正好就是一个标准 CDC-ACM 设备，所以让它做桥：

```
F407 (USART1, 115200) ──UART──> ESP32-S3 ──USB CDC──> Hub ──> DR1
                                                              /dev/ttyACM0
```

## 接线

| F407 | ESP32-S3 |
|---|---|
| USART1 TX | **GPIO18** (RX) |
| USART1 RX | **GPIO17** (TX) |
| GND | GND |

ESP32-S3 的 **USB 口**（不是 UART 那两个脚）接到 DR1 板子的 USB 口，可以中间过 Hub。

> 注意：USB 必须接 ESP32-S3 自己的 USB-C/microUSB 口。板子上另一个标着 UART 的
> 串口是给烧录/日志用的（UART0，GPIO43/44），不要拿它做数据通道。

## 烧录

```cmd
build.cmd -p COMx flash
build.cmd -p COMx monitor     REM 看日志（走 UART0，115200）
```

不知道 COM 号就先 `build.cmd -p COMx` 里换成设备管理器里看到的那个。

## 在 DR1 上验证

```sh
ls /dev/ttyACM*                    # 应该出现 /dev/ttyACM0
python3 -c 'import serial; s=serial.Serial("/dev/ttyACM0",115200,timeout=1); print(s.read(200))'
# 期望看到 $S,... 帧（F407 每 100 ms 发一帧）
```

## 设计要点

- **日志只走 UART0**：`sdkconfig.defaults` 里设了 `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`，
  否则日志会混进 USB 数据流，把 `$S` 帧冲坏。
- **两个转发任务**：`uart2usb`（上行 `$S`/`$K`）和 `usb2uart`（下行 `$G`），
  各 4 KB 栈，20 ms 轮询、1024 字节缓冲。
- **不需要 TinyUSB**：这个 IDF 版本自带的 `esp_driver_usb_serial_jtag` 就够了。

## 历史

这个工程原来是「ESP32-S3 当视觉上位机」的第一阶段（只发方波轨迹验链路）。
DR1 板子到货后，视觉算力问题解决了，ESP32-S3 改为专职做串口桥。
旧的 `track.c` / `uart_link.c` 已删除，需要的话看 git 历史。