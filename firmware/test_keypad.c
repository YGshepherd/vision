/*
 * keypad.c 的自测：喂按键序列，检查发出的 `$K` 帧。
 *
 * 编译运行（有 gcc 就行，跟 STM32 无关）：
 *     mkdir tmp
 *     gcc -std=c99 -Wall -Wextra -I firmware firmware/keypad.c firmware/test_keypad.c -o tmp/test_keypad
 *     ./tmp/test_keypad
 *
 * 覆盖的是规则最容易出错的地方：参数不齐不能开跑、越界不能开跑、
 * 模式键要能清掉上一个模式的残留、参数齐全后要补发直到视觉回话。
 */
#include <stdio.h>
#include <string.h>

#include "keypad.h"

/* 板上丝印 → key_id */
#define S1 1
#define S2 2
#define S3 3
#define S4 4
#define S7 7
#define S8 8
#define S10 10
#define S12 12
#define S13 13
#define S14 14
#define S16 16

static char g_frame[96];
static int  g_count;
static int  g_fail;

static void tx(const uint8_t *d, uint16_t n)
{
    if (n >= sizeof(g_frame)) n = (uint16_t)(sizeof(g_frame) - 1);
    memcpy(g_frame, d, n);
    g_frame[n] = '\0';
    g_count++;
}

static void check(int cond, const char *name)
{
    if (!cond) g_fail++;
    printf("  [%s] %-36s %s", cond ? "PASS" : "FAIL", name, g_frame);
}

/* 校验和对不对：$ 与 * 之间所有字节异或 */
static int cks_ok(void)
{
    const char *star = strrchr(g_frame, '*');
    unsigned want = 0, x = 0;
    if (star == NULL) return 0;
    if (sscanf(star + 1, "%2X", &want) != 1) return 0;
    for (const char *p = g_frame + 1; p < star; ++p) x ^= (unsigned char)*p;
    return x == want;
}

/* 解析捕获到的帧 */
static int frame(unsigned *mode, int *a, int *t, int *r, unsigned *flags)
{
    unsigned seq;
    if (g_frame[0] != '$') return 0;
    return sscanf(g_frame, "$K,%u,%u,%d,%d,%d,%u*", &seq, mode, a, t, r, flags) == 6;
}

int main(void)
{
    unsigned mode, flags;
    int a, t, r;

    printf("keypad.c 自测\n");

    /* ---------- 1. 打靶：S1 → * ---------- */
    keypad_init(tx);
    g_count = 0;
    keypad_event(S1, 100);
    check(frame(&mode, &a, &t, &r, &flags) && mode == 1 && flags == 0,
          "S1 打靶：先发未确认帧");
    keypad_event(S12, 200);                       /* S12 = '*' */
    check(frame(&mode, &a, &t, &r, &flags) && mode == 1 && flags == 1,
          "S1 + * ：打靶参数齐全");
    check(cks_ok(), "校验和正确");

    /* ---------- 2. 正弦：S2 → 2 5 → 1 5 → * ---------- */
    keypad_init(tx);
    keypad_event(S2, 10);
    keypad_event(S14, 20);                        /* '2' */
    keypad_event(S10, 30);                        /* '5' → A=25 */
    check(frame(&mode, &a, &t, &r, &flags) && mode == 2 && a == 25 && flags == 0,
          "正弦：输完 A 还没确认");
    keypad_event(S13, 40);                        /* '1' */
    keypad_event(S10, 50);                        /* '5' → T=1500 */
    check(frame(&mode, &a, &t, &r, &flags) && a == 25 && t == 1500 && flags == 0,
          "正弦：A/T 都输完但没按 *");
    keypad_event(S12, 60);
    check(frame(&mode, &a, &t, &r, &flags) && flags == 1 && a == 25 && t == 1500,
          "正弦 + * ：齐全");

    /* ---------- 3. 只输了半截（一位）不能开跑 ---------- */
    keypad_init(tx);
    keypad_event(S2, 10);
    keypad_event(S14, 20);                        /* 只按了 '2' */
    keypad_event(S12, 30);
    check(frame(&mode, &a, &t, &r, &flags) && flags == 0, "只输一位时 * 无效");

    /* ---------- 4. 越界不能开跑 ---------- */
    keypad_init(tx);
    keypad_event(S2, 10);
    keypad_event(S16, 20);                        /* '0' */
    keypad_event(S10, 30);                        /* '5' → A=5，越界 */
    keypad_event(S13, 40);
    keypad_event(S16, 50);                        /* '1' */
    keypad_event(S16, 60);                        /* '0' → T=1000 */
    keypad_event(S12, 70);
    check(frame(&mode, &a, &t, &r, &flags) && flags == 0 && a == 5,
          "A=5 越界，* 不生效");

    /* ---------- 5. # 清空重输 ---------- */
    keypad_event(S8, 80);                         /* '#' */
    check(frame(&mode, &a, &t, &r, &flags) && a == 0 && t == 0 && flags == 0,
          "# 清空参数（模式保留）");
    keypad_event(S14, 90);                        /* '2' */
    keypad_event(S10, 100);                       /* '5' → A=25 */
    keypad_event(S13, 110);                       /* '1' */
    keypad_event(S16, 120);                       /* '0' → T=1000 */
    keypad_event(S12, 130);
    check(frame(&mode, &a, &t, &r, &flags) && flags == 1 && a == 25 && t == 1000,
          "重输后可以确认");

    /* ---------- 6. 画圆 ---------- */
    keypad_init(tx);
    keypad_event(S3, 10);
    keypad_event(S10, 20);                        /* '5' */
    keypad_event(S16, 30);                        /* '0' → R=50 */
    keypad_event(S12, 40);
    check(frame(&mode, &a, &t, &r, &flags) && mode == 3 && r == 50 && flags == 1,
          "画圆：R=50 齐全");

    /* ---------- 7. 打印/绘图模式不吃数字 ---------- */
    keypad_init(tx);
    keypad_event(S1, 10);
    g_count = 0;
    keypad_event(S10, 20);                        /* 打靶下按数字应被忽略 */
    check(g_count == 0, "打靶模式忽略数字键");

    /* ---------- 8. 补发与停止 ---------- */
    keypad_init(tx);
    keypad_event(S1, 1000);
    keypad_event(S12, 1100);                      /* 齐全 */
    g_count = 0;
    keypad_tick(1200);                            /* 还没到 500ms */
    check(g_count == 0, "500ms 内不补发");
    keypad_tick(1700);
    check(g_count == 1 && frame(&mode, &a, &t, &r, &flags) && flags == 1,
          "500ms 后补发同一帧");
    keypad_notify_g();
    keypad_tick(3000);
    check(g_count == 1, "收到 $G 后停止补发");

    /* ---------- 9. 换模式要清掉上一个模式的参数 ---------- */
    keypad_init(tx);
    keypad_event(S2, 10);
    keypad_event(S14, 20);
    keypad_event(S10, 30);                        /* A=25 */
    keypad_event(S1, 40);                         /* 切到打靶 */
    check(frame(&mode, &a, &t, &r, &flags) && mode == 1 && a == 0 && t == 0,
          "换模式清空旧参数");

    printf("\n%s（失败 %d 项）\n", g_fail ? "有失败" : "全部通过", g_fail);
    return g_fail ? 1 : 0;
}