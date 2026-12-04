/*
 * 视觉帧解析（参考实现）
 *
 * 协议说明、使用方法、三条铁律见 protocol_parser.h。
 * 这里只做三件事：收字节 → 找 $ / * / 校验 → 按帧头分派给 $V 或 $G。
 *
 * 为什么 $V 和 $G 用同一个缓冲：串口上它们是交替出现的（A 题只发 $G），
 * 一个环形缓冲 + 一次解析最简单，也最不容易在赛场上改错。
 */
#include "protocol_parser.h"

#include <stdlib.h>
#include <string.h>

static vision_frame_t g_vision;
static gcode_frame_t  g_gcode;
static uint8_t        g_buf[VISION_BUF_SIZE];
static uint16_t       g_len;
static volatile uint8_t g_frame_ready;

/* ---------------------------------------------------------------- 收字节 */
void vision_rx_byte(uint8_t b)
{
    if (b == '$') {                 /* 新帧起始，丢弃半截旧帧 */
        g_len = 0;
        g_buf[g_len++] = b;
        return;
    }
    if (g_len == 0) return;         /* 还没见到帧头 */
    if (g_len >= VISION_BUF_SIZE - 1) { g_len = 0; return; }
    g_buf[g_len++] = b;
    if (b == '\n') g_frame_ready = 1;   /* 主循环里解析 */
}

/* ---------------------------------------------------------------- 校验 */
static uint8_t frame_checksum(const uint8_t *p, uint16_t n)
{
    uint8_t x = 0;
    while (n--) x ^= *p++;
    return x;
}

static int hex2(const char *s)
{
    int v = 0;
    if (s == NULL) return -1;
    for (int i = 0; i < 2; ++i) {
        char c = s[i];
        v <<= 4;
        if (c >= '0' && c <= '9')      v |= (c - '0');
        else if (c >= 'A' && c <= 'F') v |= (c - 'A' + 10);
        else if (c >= 'a' && c <= 'f') v |= (c - 'a' + 10);
        else return -1;
    }
    return v;
}

/* 把 "V,a,b,c..." / "G,a,b..." 按逗号切开，返回字段数（含帧头字母） */
static int split(char *p, char *tok[], int max)
{
    int n = 0;
    tok[n] = strtok(p, ",");
    if (tok[n] == NULL) return 0;
    n = 1;
    while (n < max) {
        tok[n] = strtok(NULL, ",");
        if (tok[n] == NULL) break;
        n++;
    }
    return n;
}

/* ---------------------------------------------------------------- $V */
static int parse_v(uint32_t now_ms)
{
    char *tok[VISION_FIELDS];
    char *p = (char *)g_buf + 1;
    if (split(p, tok, VISION_FIELDS) != VISION_FIELDS) return FRAME_NONE;
    if (tok[0][0] != 'V') return FRAME_NONE;

    g_vision.seq         = (uint16_t)atoi(tok[1]);
    g_vision.state       = (uint8_t)atoi(tok[2]);
    g_vision.id          = (int16_t)atoi(tok[3]);
    strncpy(g_vision.cls, tok[4], sizeof(g_vision.cls) - 1);
    g_vision.cls[sizeof(g_vision.cls) - 1] = '\0';
    strncpy(g_vision.color, tok[5], sizeof(g_vision.color) - 1);
    g_vision.color[sizeof(g_vision.color) - 1] = '\0';
    g_vision.u           = (int16_t)atoi(tok[6]);
    g_vision.v           = (int16_t)atoi(tok[7]);
    g_vision.ex_cdeg     = (int16_t)atoi(tok[8]);
    g_vision.ey_cdeg     = (int16_t)atoi(tok[9]);
    g_vision.yaw_cdeg    = (int16_t)atoi(tok[10]);
    g_vision.pitch_cdeg  = (int16_t)atoi(tok[11]);
    g_vision.conf_milli  = (uint16_t)atoi(tok[12]);
    g_vision.age_ms      = (uint16_t)atoi(tok[13]);
    g_vision.valid       = (uint8_t)(atoi(tok[14]) & 0x01);
    g_vision.search      = (uint8_t)((atoi(tok[14]) >> 1) & 0x01);
    g_vision.last_ms     = now_ms;
    return FRAME_V;
}

/* ---------------------------------------------------------------- $G */
static int parse_g(uint32_t now_ms)
{
    char *tok[GCODE_FIELDS];
    char *p = (char *)g_buf + 1;
    if (split(p, tok, GCODE_FIELDS) != GCODE_FIELDS) return FRAME_NONE;
    if (tok[0][0] != 'G') return FRAME_NONE;

    g_gcode.seq        = (uint16_t)atoi(tok[1]);
    g_gcode.mode       = (uint8_t)atoi(tok[2]);
    g_gcode.yaw_cdeg   = (int16_t)atoi(tok[3]);      /* 绝对角度，0.01° */
    g_gcode.pitch_cdeg = (int16_t)atoi(tok[4]);
    g_gcode.laser      = (uint8_t)(atoi(tok[5]) ? 1 : 0);
    g_gcode.flags      = (uint8_t)atoi(tok[6]);
    g_gcode.last_ms    = now_ms;
    return FRAME_G;
}

/* ---------------------------------------------------------------- 主入口 */
int vision_poll(uint32_t now_ms)
{
    if (!g_frame_ready) return FRAME_NONE;
    g_frame_ready = 0;

    uint16_t len = g_len;
    g_len = 0;
    if (len < 8 || g_buf[0] != '$') return FRAME_NONE;
    g_buf[len - 1] = '\0';                       /* 去掉 \n，留 \r */

    char *star = strrchr((char *)g_buf, '*');
    if (star == NULL || strlen(star) < 3) return FRAME_NONE;
    int want = hex2(star + 1);
    if (want < 0) return FRAME_NONE;
    uint8_t got = frame_checksum(g_buf + 1, (uint16_t)(star - (char *)g_buf) - 1);
    if (got != (uint8_t)want) return FRAME_NONE;  /* 校验失败，整帧丢弃 */

    *star = '\0';

    char *p = (char *)g_buf + 1;
    if (p[0] == 'V' && p[1] == ',') return parse_v(now_ms);
    if (p[0] == 'G' && p[1] == ',') return parse_g(now_ms);
    return FRAME_NONE;
}

/* ---------------------------------------------------------------- 取值 */
int vision_get(vision_frame_t *out, uint32_t now_ms)
{
    if (out == NULL) return 0;
    if (now_ms - g_vision.last_ms > VISION_TIMEOUT_MS) {
        g_vision.valid = 0;      /* 视觉断流：立刻停，不要保持上一条指令 */
        return 0;
    }
    *out = g_vision;
    return out->valid;
}

int gcode_get(gcode_frame_t *out, uint32_t now_ms)
{
    if (out == NULL) return 0;
    *out = g_gcode;

    /* 超时或本帧无效：强制关激光。激光常亮是直接判负项，
     * 所以这里不是"返回 0 让上层自己判断"，而是把 laser 清零了再返回。 */
    if (now_ms - g_gcode.last_ms > GCODE_TIMEOUT_MS || !(g_gcode.flags & GFLAG_VALID)) {
        out->laser = 0;
        return 0;
    }
    return 1;
}

void vision_reset(void)
{
    memset(&g_vision, 0, sizeof(g_vision));
    memset(&g_gcode, 0, sizeof(g_gcode));
    memset(g_buf, 0, sizeof(g_buf));
    g_len = 0;
    g_frame_ready = 0;
}