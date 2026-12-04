/*
 * protocol_parser 的自测：喂真实帧，验证解析、校验、超时三条线。
 *
 * 编译运行（Windows / Linux 都行，只要有 gcc）：
 *     mkdir tmp                       # .gitignore 已忽略这个目录；Windows 用 mkdir tmp
 *     gcc -std=c99 -Wall -Wextra -I firmware \
 *         firmware/protocol_parser.c firmware/test_protocol.c -o tmp/test_protocol
 *     ./tmp/test_protocol
 *
 * 这些帧不是编的：$G 的几条是 run_mission.py 实际打出来的，
 * $V 那条是 docs/视觉-下位机对接.md 里的例子，校验和都算对了才能进这里。
 */
#include <stdio.h>
#include <string.h>

#include "protocol_parser.h"

static int g_fail;

static void check(int cond, const char *name)
{
    if (!cond) g_fail++;
    printf("  [%s] %s\n", cond ? "PASS" : "FAIL", name);
}

static void feed(const char *s)
{
    for (const char *p = s; *p; ++p) vision_rx_byte((uint8_t)*p);
}

int main(void)
{
    uint32_t now = 1000;
    gcode_frame_t g;
    vision_frame_t v;
    int r;

    printf("protocol_parser 自测\n");

    /* ---------- 1. $G 正常帧 ---------- */
    vision_reset();
    feed("$G,160,1,645,872,1,1*4B\r\n");
    r = vision_poll(now);
    check(r == FRAME_G, "$G 帧被识别");
    check(gcode_get(&g, now) == 1, "有效帧取得到");
    check(g.seq == 160 && g.mode == MODE_TARGET, "$G 的 seq/mode");
    check(g.yaw_cdeg == 645 && g.pitch_cdeg == 872, "$G 的绝对角度");
    check(g.laser == 1 && g.flags == GFLAG_VALID, "$G 的 laser/flags");

    /* ---------- 2. 负角度、激光灭 ---------- */
    now += 10;
    feed("$G,1024,2,-1830,450,1,1*64\r\n");
    r = vision_poll(now);
    check(r == FRAME_G, "负角度帧被识别");
    check(gcode_get(&g, now) == 1 && g.yaw_cdeg == -1830 && g.pitch_cdeg == 450,
          "负角度解析正确（不能被 atoi 搞成无符号）");

    now += 10;
    feed("$G,0,1,36,19,0,1*4A\r\n");
    vision_poll(now);
    check(gcode_get(&g, now) == 1 && g.laser == 0, "laser=0 的帧照常有效");

    /* ---------- 3. 校验错必须整帧丢弃 ---------- */
    now += 10;
    feed("$G,999,1,1,1,1,1*00\r\n");       /* 故意写错校验 */
    r = vision_poll(now);
    check(r == FRAME_NONE, "校验错的帧被丢弃");
    check(gcode_get(&g, now) == 1 && g.seq == 0, "坏帧不刷新时间戳（拿到的还是上一帧）");

    /* ---------- 4. 超时必须停 ---------- */
    now += GCODE_TIMEOUT_MS + 1;
    check(gcode_get(&g, now) == 0, "超时后 gcode_get 返回 0");
    check(g.laser == 0, "超时后 laser 被强制清零（不能保持点亮）");

    /* ---------- 5. flags 没置有效位 ---------- */
    now += 10;
    feed("$G,7,3,100,-100,1,2*6D\r\n");    /* flags=2：只有故障位，没有 bit0 */
    vision_poll(now);
    check(gcode_get(&g, now) == 0, "flags.bit0=0 不执行");
    check(g.laser == 0, "flags.bit0=0 时 laser 也必须清 0");

    /* ---------- 6. $V 跟踪帧 ---------- */
    now += 10;
    feed("$V,1243,4,7,red_obj,RED,247,358,-235,108,-4512,7368,940,4,1*7B\r\n");
    r = vision_poll(now);
    check(r == FRAME_V, "$V 帧被识别");
    check(vision_get(&v, now) == 1, "$V 有效帧取得到");
    check(v.seq == 1243 && v.state == VS_LOCKED && v.id == 7, "$V 的 seq/state/id");
    check(strcmp(v.cls, "red_obj") == 0 && strcmp(v.color, "RED") == 0, "$V 的字符串字段");
    check(v.u == 247 && v.v == 358, "$V 的像素坐标");
    check(v.ex_cdeg == -235 && v.ey_cdeg == 108, "$V 的角度偏差");
    check(v.yaw_cdeg == -4512 && v.pitch_cdeg == 7368, "$V 的角速度");
    check(v.conf_milli == 940 && v.age_ms == 4, "$V 的 conf/age");

    now += VISION_TIMEOUT_MS + 1;
    check(vision_get(&v, now) == 0, "$V 超时后返回 0");

    /* ---------- 7. 半截帧之后能重新同步 ---------- */
    now += 10;
    feed("$G,123");                        /* 没换行，半截 */
    feed("$G,1,1,10,20,0,1");              /* 直接接新帧头 */
    /* 上面这帧没有校验，应该被丢；再发一条完整的 */
    r = vision_poll(now);
    check(r == FRAME_NONE, "半截帧不产生垃圾数据");

    now += 10;
    feed("$G,2,4,0,0,1,1*41\r\n");
    r = vision_poll(now);
    check(r == FRAME_G && gcode_get(&g, now) == 1 && g.seq == 2, "帧头重同步后能正常解析");

    printf("\n%s（失败 %d 项）\n", g_fail ? "有失败" : "全部通过", g_fail);
    return g_fail ? 1 : 0;
}