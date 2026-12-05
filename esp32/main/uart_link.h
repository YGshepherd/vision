#ifndef UART_LINK_H
#define UART_LINK_H

#include <stdint.h>

/* 与 STM32F407 的串口链路（`$G` 下行 100 Hz，`$S` / `$K` 上行）
 *
 * 接线（可按需改 GPIO）：
 *   ESP32-S3 GPIO17 (TX) ──> F407 USART RX
 *   ESP32-S3 GPIO18 (RX) <── F407 USART TX
 *   GND ──────────────────── GND          ← 必须共地，否则收不到
 */

#define LINK_UART_PORT      1
#define LINK_UART_TX_GPIO   17
#define LINK_UART_RX_GPIO   18
#define LINK_BAUD           115200

typedef struct
{
    uint32_t tx_frames;     /* 已发出的 $G 帧数 */
    uint32_t tx_errors;     /* 写失败次数 */
    uint32_t rx_lines;      /* 收到的完整行数 */
    uint32_t rx_bad;        /* 校验错的 $K / $S 行数 */
    uint32_t rx_k;          /* 收到的合法 $K 帧（按键选模式） */
    uint32_t rx_s;          /* 收到的合法 $S 帧（下位机状态） */
    int16_t  last_yaw_cdeg; /* 最近一条 $S 里的实测角 */
    int16_t  last_pitch_cdeg;
    uint8_t  last_flags;
} link_stats_t;

/* 初始化 UART 并起接收任务 */
void link_start(void);

/* 发一帧 `$G`（100 Hz 调用，非阻塞） */
void link_send_g(uint16_t seq, uint8_t mode, float yaw_deg, float pitch_deg,
                 uint8_t laser);

/* 读统计（给日志用） */
void link_get_stats(link_stats_t *out);

#endif