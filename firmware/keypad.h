/*
 * 车上 4×4 矩阵键盘（HW-834）：选模式 + 输入 A/T/R
 *
 * 为什么按键放 F407 不放香橙派：
 *   · F407 上电 1 秒就能按键，派开机要 25~40 s；
 *   · 派上跑 OpenCV，按键扫描还得再开线程，容易掉帧；
 *   · 派挂了也不影响选模式。
 *
 * 分工：按键 → F407 拼 `$K` 帧 → 串口 → 香橙派（视觉按参数编译轨迹）。
 *
 * 按键布局（按板上丝印 S1~S16，16 个全用）：
 *
 *      S1 打靶   S2 正弦   S3 画圆   S4 循迹
 *      S5  7     S6  8     S7  9     S8  #
 *      S9  4     S10 5     S11 6     S12 *
 *      S13 1     S14 2     S15 3     S16 0
 *
 * 输入规则（固定两位，不用分隔符）：
 *      打靶   S1 → *
 *      正弦   S2 → A 两位（10~30mm）→ T 两位（10~20，单位 0.1s）→ *
 *      画圆   S3 → R 两位（30~80mm）→ *
 *      循迹   S4 → *
 *      #      清空重输（保留模式）；* 参数齐全才认
 *
 * 帧格式：$K,seq,mode,a_mm,t_ms,r_mm,flags*XX
 *      flags bit0 = 1 表示参数齐全、可以开始；0 只是"正在输入"，
 *      上位机拿它当屏幕显示用（省一个 OLED）。
 */
#ifndef KEYPAD_H
#define KEYPAD_H

#include <stdint.h>

#define KP_MODE_NONE    0
#define KP_MODE_TARGET  1
#define KP_MODE_SINE    2
#define KP_MODE_CIRCLE  3
#define KP_MODE_TRACK   4

#define KEYPAD_RESEND_MS 500u    /* 参数齐全后每 500ms 重发一次，直到收到 $G */

/* 发一帧出去的函数：接 HAL_UART_Transmit / DMA 都行 */
typedef void (*keypad_tx_fn)(const uint8_t *data, uint16_t len);

/* 初始化。tx 不能为空。 */
void keypad_init(keypad_tx_fn tx);

/* 一个按键事件。key_id = 1..16 对应板上 S1..S16，由 keypad_stm32.c 扫描后调进来。
 * 已经在 keypad.c 里做完消抖，这里只处理"按下"这一下。 */
void keypad_event(uint8_t key_id, uint32_t now_ms);

/* 主循环里每 10ms 调一次：参数齐全后负责 500ms 补发 */
void keypad_tick(uint32_t now_ms);

/* 收到第一帧 $G 后调一次：说明视觉已经开始执行，停止补发按键帧 */
void keypad_notify_g(void);

uint8_t keypad_mode(void);
uint8_t keypad_is_complete(void);

#endif /* KEYPAD_H */