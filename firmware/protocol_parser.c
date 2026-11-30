/*
 * 视觉帧解析示例（STM32 / 任何 MCU 可用）
 *
 * 协议：$V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf_milli,age_ms,flags*XX\r\n
 * 要点：
 *   1) 串口中断里只做"收字节进环形缓冲"，解析放主循环，别在中断里 split 字符串；
 *   2) 校验失败直接丢帧，不要试图纠错；
 *   3) 超过 200ms 没有新帧，必须让执行机构停下（fail-safe），
 *      这是电赛现场最容易忽略、也最容易扣分的一条。
 */
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

#define VISION_TIMEOUT_MS   200u
#define VISION_BUF_SIZE     128u
#define VISION_FIELDS       15      /* 含开头的 "V" */

typedef enum {
    VS_SEARCHING = 0, VS_DETECTED = 1, VS_TRACKING = 2,
    VS_STABLE = 3, VS_LOCKED = 4, VS_LOST = 5
} vision_state_t;

typedef struct {
    uint16_t seq;
    uint8_t  state;
    int16_t  id;          /* -1 表示无目标 */
    char     cls[13];
    char     color[9];
    int16_t  u, v;        /* 瞄准点像素；-32768 表示无效 */
    int16_t  ex_cdeg;     /* 水平角偏差 0.01deg，正=目标在右，位置环用它 */
    int16_t  ey_cdeg;     /* 竖直角偏差 0.01deg，正=目标在下 */
    int16_t  yaw_cdeg;    /* 角速度指令 0.01 deg/s，正=右转 */
    int16_t  pitch_cdeg;
    uint16_t conf_milli;
    uint16_t age_ms;
    uint8_t  valid;
    uint8_t  search;
    uint32_t last_ms;     /* 收到该帧的时间戳 */
} vision_frame_t;

static vision_frame_t g_vision;
static uint8_t  g_buf[VISION_BUF_SIZE];
static uint16_t g_len;
static volatile uint8_t g_frame_ready;

/* ---- 串口中断里调用 ---- */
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

/* ---- 异或校验 ---- */
static uint8_t frame_checksum(const uint8_t *p, uint16_t n)
{
    uint8_t x = 0;
    while (n--) x ^= *p++;
    return x;
}

static int hex2(const char *s)
{
    int v = 0;
    for (int i = 0; i < 2; ++i) {
        char c = s[i];
        v <<= 4;
        if (c >= '0' && c <= '9') v |= (c - '0');
        else if (c >= 'A' && c <= 'F') v |= (c - 'A' + 10);
        else if (c >= 'a' && c <= 'f') v |= (c - 'a' + 10);
        else return -1;
    }
    return v;
}

/* ---- 主循环里调用：返回 1 表示解析到一帧有效数据 ---- */
int vision_poll(uint32_t now_ms)
{
    if (!g_frame_ready) return 0;
    g_frame_ready = 0;

    uint16_t len = g_len;
    g_len = 0;
    if (len < 8 || g_buf[0] != '$') return 0;
    g_buf[len - 1] = '\0';                       /* 去掉 \n，留 \r */

    char *star = strrchr((char *)g_buf, '*');
    if (!star || strlen(star) < 3) return 0;
    int want = hex2(star + 1);
    if (want < 0) return 0;
    uint8_t got = frame_checksum(g_buf + 1, (uint16_t)(star - (char *)g_buf) - 1);
    if (got != (uint8_t)want) return 0;           /* 校验失败，丢 */

    *star = '\0';
    char *p = (char *)g_buf + 1;
    if (p[0] != 'V' || p[1] != ',') return 0;

    char *tok[VISION_FIELDS];
    int n = 0;
    tok[n++] = strtok(p, ",");
    while (n < VISION_FIELDS && (tok[n] = strtok(NULL, ",")) != NULL) n++;
    if (n != VISION_FIELDS) return 0;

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
    return 1;
}

/* ---- 控制周期里调用：拿目标，超时就返回 0 ---- */
int vision_get(vision_frame_t *out, uint32_t now_ms)
{
    if (now_ms - g_vision.last_ms > VISION_TIMEOUT_MS) {
        g_vision.valid = 0;      /* 视觉断流：立刻停，不要保持上一条指令 */
        return 0;
    }
    *out = g_vision;
    return out->valid;
}