# firmware/ —— 视觉 ↔ 下位机 的对接代码

这个文件夹里**只有下位机（STM32F407）要用的东西**。上位机（香橙派）的角色、
赛题约束、时序补偿这些在看 `../docs/视觉-下位机对接.md`，这里只说怎么接进工程。

## 文件清单

| 文件 | 作用 | 要不要改 |
|---|---|---|
| `protocol_parser.h` | 帧类型、超时宏、对外接口 | 不用改 |
| `protocol_parser.c` | 解析 `$V` / `$G`，校验、超时、取帧 | 不用改 |
| `keypad.h` | 4×4 键盘接口、模式编号、按键布局说明 | 不用改 |
| `keypad.c` | 按键状态机 + 拼 `$K` 帧（**纯逻辑，不碰 GPIO**） | 不用改 |
| `keypad_stm32.c` | HAL 矩阵扫描 + 20 ms 消抖 | **改顶部 8 个引脚宏** |
| `test_protocol.c` | `protocol_parser.c` 的主机自测（25 项） | 不用改 |
| `test_keypad.c` | `keypad.c` 的主机自测（16 项） | 不用改 |

两个 `test_*.c` 是给 PC 上 gcc 跑的，**不要加进 Keil/CubeIDE 工程**。

## 接进 CubeMX 工程

1. 把 `protocol_parser.c`、`keypad.c`、`keypad_stm32.c` 三个 `.c` 和它们的 `.h`
   加到工程里（CubeIDE：右键 `Core/Src` → Import，或直接把文件拷进去）。
2. **GPIO**：
   - `R1~R4`：推挽输出，初始电平**高**
   - `C1~C4`：输入，**上拉**（Pull-up）
   - 8 个脚随便挑空闲的，别和 USART、步进、编码器冲突
3. **USART**：115200 8N1，收发都要。建议 DMA + IDLE 中断收，
   中断里只把字节丢进环形缓冲，解析放主循环。
4. 改 `keypad_stm32.c` 顶部的 `KP_R1_PORT/PIN … KP_C4_PORT/PIN` 8 组宏。

## 主循环要调的东西

```c
/* 串口发一帧：换成你自己的实现 */
static void uart_send(const uint8_t *data, uint16_t len)
{
    HAL_UART_Transmit(&huart1, (uint8_t *)data, len, 50);
}

int main(void)
{
    /* ... CubeMX 初始化 ... */
    vision_reset();
    keypad_init(uart_send);

    while (1) {
        uint32_t now = HAL_GetTick();

        /* 1) 串口收字节：在中断回调里 */
        /*    void HAL_UART_RxCpltCallback(...) { vision_rx_byte(byte); } */

        /* 2) 主循环解析 */
        int t = vision_poll(now);

        /* 3) 取 $G：超时或 flags.bit0=0 时 gcode_get 返回 0，且 laser 被清 0 */
        gcode_frame_t g;
        if (t == FRAME_G) {
            keypad_notify_g();              /* 视觉开始发帧了，不用再补发按键 */
        }
        if (gcode_get(&g, now)) {
            motor_set_target(g.yaw_cdeg, g.pitch_cdeg);   /* 绝对角度，0.01° */
            laser_set(g.laser);                            /* 直接驱动，别做"保持" */
        } else {
            motor_stop();
            laser_set(0);                                  /* 超时先关激光 */
        }

        /* 4) 键盘 */
        keypad_stm32_poll(now);
        keypad_tick(now);

        HAL_Delay(1);
    }
}
```

## 三条最容易犯的错

1. **激光常亮** —— 规则里是判负项。`gcode_get()` 已经帮你把 `laser` 清零了，
   照它的返回值驱动就不会漏。
2. **上电自动回零** —— 视觉发的是"相对标定那一刻姿态"的绝对角度，
   F407 只要自己回零，两边零点就差一个角度，画出来整体平移且不报错。
   上电别动云台，把当前编码器读数当 0。
3. **在中断里解析** —— `strtok`/`snprintf` 放中断会拖垮时序，也会和主循环抢缓冲。

## 本机自测（不用板子）

```bash
mkdir tmp
gcc -std=c99 -Wall -Wextra -I firmware \
    firmware/protocol_parser.c firmware/test_protocol.c -o tmp/test_protocol
gcc -std=c99 -Wall -Wextra -I firmware \
    firmware/keypad.c firmware/test_keypad.c -o tmp/test_keypad
./tmp/test_protocol      # 25 项
./tmp/test_keypad        # 16 项
```

`keypad_stm32.c` 依赖 HAL，本机编不了（在板子上才是真的）。