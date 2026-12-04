/*
 * 4×4 矩阵键盘的扫描（STM32 HAL）—— 扫到按键就调 keypad_event()
 *
 * 接线（HW-834，板上丝印 C4 C3 C2 C1 R1 R2 R3 R4）：
 *      R1~R4 → 4 个 GPIO 推挽输出（默认输出高）
 *      C1~C4 → 4 个 GPIO 输入 + 上拉（CubeMX 里选 Input / Pull-up）
 * 扫描方法：每次只把一行拉低，读 4 列；读到低电平说明该行该列的键按下了。
 *
 * 下面 8 组宏按你板子的实际引脚改。正点原子探索者的 KEY 区常见在 PE2~PE6 等，
 * 随便找 8 个空闲脚都行，只要别和 USART/步进/编码器冲突。
 *
 * 主循环里两个调用：
 *      keypad_stm32_poll(HAL_GetTick());
 *      keypad_tick(HAL_GetTick());
 */
#include "keypad.h"
#include "main.h"

/* ======== 按你的板子改这 8 行 ======== */
#define KP_R1_PORT   GPIOE
#define KP_R1_PIN    GPIO_PIN_0
#define KP_R2_PORT   GPIOE
#define KP_R2_PIN    GPIO_PIN_1
#define KP_R3_PORT   GPIOE
#define KP_R3_PIN    GPIO_PIN_2
#define KP_R4_PORT   GPIOE
#define KP_R4_PIN    GPIO_PIN_3

#define KP_C1_PORT   GPIOE
#define KP_C1_PIN    GPIO_PIN_4
#define KP_C2_PORT   GPIOE
#define KP_C2_PIN    GPIO_PIN_5
#define KP_C3_PORT   GPIOE
#define KP_C3_PIN    GPIO_PIN_6
#define KP_C4_PORT   GPIOE
#define KP_C4_PIN    GPIO_PIN_7
/* ==================================== */

typedef struct {
    GPIO_TypeDef *port;
    uint16_t      pin;
} kp_pin_t;

static const kp_pin_t kp_rows[4] = {
    {KP_R1_PORT, KP_R1_PIN}, {KP_R2_PORT, KP_R2_PIN},
    {KP_R3_PORT, KP_R3_PIN}, {KP_R4_PORT, KP_R4_PIN},
};

static const kp_pin_t kp_cols[4] = {
    {KP_C1_PORT, KP_C1_PIN}, {KP_C2_PORT, KP_C2_PIN},
    {KP_C3_PORT, KP_C3_PIN}, {KP_C4_PORT, KP_C4_PIN},
};

static void kp_short_delay(void)
{
    /* 行列之间有几 pF 电容 + 上拉的 RC，几微秒就稳了。
     * 这里用空转代替 HAL_Delay(0)（后者粒度是 1ms，太慢）。 */
    for (volatile int i = 0; i < 200; ++i) {
        __NOP();
    }
}

/* 扫一遍矩阵：返回 1..16（S1..S16），没按键返回 0 */
static uint8_t kp_scan(void)
{
    for (int r = 0; r < 4; ++r) {
        for (int i = 0; i < 4; ++i) {
            HAL_GPIO_WritePin(kp_rows[i].port, kp_rows[i].pin,
                              (i == r) ? GPIO_PIN_RESET : GPIO_PIN_SET);
        }
        kp_short_delay();
        for (int c = 0; c < 4; ++c) {
            if (HAL_GPIO_ReadPin(kp_cols[c].port, kp_cols[c].pin) == GPIO_PIN_RESET) {
                return (uint8_t)(r * 4 + c + 1);
            }
        }
    }
    return 0;
}

/* 主循环里每 10ms 调一次：消抖 + 只在"按下那一下"触发一次 */
void keypad_stm32_poll(uint32_t now_ms)
{
    static uint32_t last_ms;
    static uint8_t  last_raw;
    static uint8_t  stable;
    static uint8_t  held;           /* 已经报过、还没松手的那个键 */

    uint8_t raw;

    if ((uint32_t)(now_ms - last_ms) < 10u) return;
    last_ms = now_ms;

    raw = kp_scan();

    if (raw == last_raw) {
        if (stable < 3) stable++;
    } else {
        last_raw = raw;
        stable = 0;
    }

    if (stable < 2) return;         /* 连续 20ms 不变才认 */

    if (raw == 0) {
        held = 0;                   /* 松手，允许下一次触发 */
    } else if (raw != held) {
        held = raw;
        keypad_event(raw, now_ms);
    }
}