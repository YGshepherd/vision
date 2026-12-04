/*
 * 4×4 键盘的纯逻辑：按键序列 → 参数 → `$K` 帧
 *
 * 这里故意不碰任何 GPIO，所以能在 PC 上用 gcc 直接编译测试
 * （见 test_keypad.c）。硬件扫描在 keypad_stm32.c 里。
 */
#include "keypad.h"

#include <stdio.h>

static keypad_tx_fn g_tx;

static uint8_t  g_mode;        /* 0 未选；1..4 = 打靶/正弦/画圆/循迹 */
static uint8_t  g_field;       /* 已输完的数字字段数：正弦 0=A 1=T 2=齐；圆 0=R 1=齐 */
static uint8_t  g_digits;      /* 当前字段已按了几位（0 或 1） */
static uint8_t  g_d1;          /* 第一位数字暂存 */
static int      g_a_mm;
static int      g_t_ms;
static int      g_r_mm;
static uint8_t  g_complete;
static uint8_t  g_g_seen;      /* 收到过 $G 就不补发了 */
static uint16_t g_seq;
static uint32_t g_last_tx;

/* S1..S16 → 字符。前 4 个是模式键，没有字符 */
static char id_char(uint8_t id)
{
    static const char tbl[17] = {
        0,
        0, 0, 0, 0,                              /* S1..S4  模式键 */
        '7', '8', '9', '#',                      /* S5..S8  */
        '4', '5', '6', '*',                      /* S9..S12 */
        '1', '2', '3', '0'                       /* S13..S16*/
    };
    return (id >= 1 && id <= 16) ? tbl[id] : 0;
}

/* 参数是否齐全且不越界 */
static uint8_t params_ready(void)
{
    if (g_mode == KP_MODE_TARGET || g_mode == KP_MODE_TRACK) {
        return 1;
    }
    if (g_digits != 0) {                    /* 还有半截数字没输完 */
        return 0;
    }
    if (g_mode == KP_MODE_SINE) {
        if (g_field < 2) return 0;
        return (g_a_mm >= 10 && g_a_mm <= 30 && g_t_ms >= 1000 && g_t_ms <= 2000);
    }
    if (g_mode == KP_MODE_CIRCLE) {
        return (g_field >= 1 && g_r_mm >= 30 && g_r_mm <= 80);
    }
    return 0;
}

/* 拼一帧 $K 并通过回调发出去 */
static void emit(uint8_t complete, uint32_t now_ms)
{
    char body[48];
    uint8_t buf[64];
    uint8_t x = 0;
    int n, m;

    n = snprintf(body, sizeof(body), "K,%u,%u,%d,%d,%d,%u",
                 (unsigned)g_seq, (unsigned)g_mode,
                 g_a_mm, g_t_ms, g_r_mm, complete ? 1u : 0u);
    if (n <= 0 || n >= (int)sizeof(body)) return;

    for (int i = 0; i < n; ++i) x ^= (uint8_t)body[i];
    m = snprintf((char *)buf, sizeof(buf), "$%s*%02X\r\n", body, (unsigned)x);
    if (m <= 0 || m >= (int)sizeof(buf)) return;

    if (g_tx) g_tx(buf, (uint16_t)m);
    g_last_tx = now_ms;
    g_complete = complete;
}

/* 清空参数（保留模式） */
static void clear_entry(void)
{
    g_field = 0;
    g_digits = 0;
    g_d1 = 0;
    g_a_mm = 0;
    g_t_ms = 0;
    g_r_mm = 0;
    g_complete = 0;
}

void keypad_init(keypad_tx_fn tx)
{
    g_tx = tx;
    g_mode = KP_MODE_NONE;
    g_seq = 0;
    g_g_seen = 0;
    g_last_tx = 0;
    clear_entry();
}

void keypad_event(uint8_t key_id, uint32_t now_ms)
{
    char c;

    if (key_id < 1 || key_id > 16) return;

    /* ---- 模式键：S1..S4 ---- */
    if (key_id <= 4) {
        g_mode = key_id;
        clear_entry();
        g_seq++;
        emit(0, now_ms);
        return;
    }

    c = id_char(key_id);

    /* ---- 清除 ---- */
    if (c == '#') {
        clear_entry();
        g_seq++;
        emit(0, now_ms);
        return;
    }

    /* ---- 确认开始 ---- */
    if (c == '*') {
        g_seq++;
        emit(params_ready() ? 1u : 0u, now_ms);
        return;
    }

    /* ---- 数字 ---- */
    if (c >= '0' && c <= '9') {
        int v;
        if (g_mode == KP_MODE_NONE || g_mode == KP_MODE_TARGET || g_mode == KP_MODE_TRACK) {
            return;                     /* 这三种模式不要参数 */
        }
        if (g_digits == 0) {
            g_d1 = (uint8_t)(c - '0');
            g_digits = 1;
        } else {
            v = g_d1 * 10 + (c - '0');
            g_digits = 0;
            if (g_mode == KP_MODE_SINE) {
                if (g_field == 0 && g_field < 2) { g_a_mm = v; g_field = 1; }
                else if (g_field == 1) {           g_t_ms = v * 100; g_field = 2; }
            } else if (g_mode == KP_MODE_CIRCLE) {
                if (g_field == 0) { g_r_mm = v; g_field = 1; }
            }
        }
        g_seq++;
        emit(0, now_ms);                /* 每按一位都发，上位机大屏跟着显示 */
        return;
    }
}

void keypad_tick(uint32_t now_ms)
{
    if (!g_complete || g_g_seen) return;
    if ((uint32_t)(now_ms - g_last_tx) < KEYPAD_RESEND_MS) return;

    /* 重发同一帧（seq 不变）：上位机据此去重，屏幕上不会刷屏 */
    emit(1, now_ms);
}

void keypad_notify_g(void)
{
    g_g_seen = 1;
}

uint8_t keypad_mode(void)     { return g_mode; }
uint8_t keypad_is_complete(void) { return g_complete; }