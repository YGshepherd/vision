# ESP32-S3 视觉中转板

把电脑通过 WiFi 发来的控制帧（`$V` / `$G`）转发给 STM32F407 的 UART，
并把 STM32 的 `$S` 回传转发给电脑。

- 接线、联调、故障排查：见 [`../../docs/ESP32S3-中转接线.md`](../../docs/ESP32S3-中转接线.md)
- 协议定义：见 [`../../docs/视觉-下位机对接.md`](../../docs/视觉-下位机对接.md)

## 编译

标准 ESP-IDF 工程（用你机器上的 IDF v6.1）：

```powershell
idf.py set-target esp32s3
idf.py -p COM8 build flash monitor
```

## 引脚

| 功能 | GPIO | 板子丝印 |
|---|---|---|
| UART2 TX | GPIO11 | 19（TX2） |
| UART2 RX | GPIO10 | 18（RX2） |

改引脚只需改 `main/main.c` 顶部的 `UART_TX_GPIO` / `UART_RX_GPIO`。

> UART0（丝印 36/37）被板载 CH340 占用，不要拿去接 STM32。

## 端口

| 端口 | 方向 | 内容 |
|---|---|---|
| 5001 | 电脑 → 板 | `$V` |
| 5002 | 电脑 → 板 | `$G` |
| 5003 | 板 → 电脑 | `$S` |

## WiFi

默认开热点 `CAR-VISION` / `12345678`，IP `192.168.4.1`。
改成连路由器：`WIFI_USE_AP 0` + 填 `STA_SSID` / `STA_PASS`。