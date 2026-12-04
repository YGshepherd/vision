/*
 * 视觉帧解析（参考实现）—— STM32 / 任何 MCU 都能直接用
 *
 * 协议：一行 ASCII，'$' 开头，'*' 后跟两位十六进制异或校验，'\r\n' 结尾。
 *
 *     $V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf,age,flags*XX
 *         ↑ 跟踪用（50 Hz）。A 题用不到，留着做目标抓取。
 *
 *     $G,seq,mode,yaw_cdeg,pitch_cdeg,laser,flags*XX
 *         ↑ 打靶/绘图用（100 Hz）。A 题全靠它。
 *
 * 用法（主循环，不要放中断里）：
 *     while (1) {
 *         gcode_frame_t g;
 *         if (vision_poll(now_ms) == FRAME_G && gcode_get(&g, now_ms)) {
 *             target_yaw   = g.yaw_cdeg;       // 绝对角度，0.01°
 *             target_pitch = g.pitch_cdeg;
 *             laser_on     = g.laser;
 *         } else {
 *             laser_on = 0;                    // 超时/无效：先关激光，再停转
 *         }
 *     }
 *
 * 三条铁律（违反任何一条都可能直接判负）：
 *   1) 中断里只把字节推进环形缓冲，解析放主循环；
 *   2) 校验失败整帧丢弃，不要纠错；
 *   3) 超时（$G 100ms / $V 200ms）必须停 + 关激光，**不能保持上一条指令**。
 */
#ifndef VISION_PROTOCOL_H
#define VISION_PROTOCOL_H

#include <stdint.h>

/* ---------- 超时 ---------- */
#define VISION_TIMEOUT_MS   200u    /* $V 50Hz，丢 10 帧算断流 */
#define GCODE_TIMEOUT_MS    100u    /* $G 100Hz，丢 10 帧算断流 */

/* ---------- 缓冲区 ---------- */
#define VISION_BUF_SIZE     128u
#define VISION_FIELDS       15      /* $V 字段数（含开头的 "V"） */
#define GCODE_FIELDS        7       /* $G 字段数（含开头的 "G"） */

/* ---------- vision_poll() 的返回值 ---------- */
#define FRAME_NONE          0
#define FRAME_V             1
#define FRAME_G             2

typedef enum {
    VS_SEARCHING = 0, VS_DETECTED = 1, VS_TRACKING = 2,
    VS_STABLE = 3, VS_LOCKED = 4, VS_LOST = 5
} vision_state_t;

/* $G 的 mode 字段 */
#define MODE_TARGET         1       /* 四点打靶 */
#define MODE_SINE           2       /* 画正弦 */
#define MODE_CIRCLE         3       /* 画圆 */
#define MODE_HOME           4       /* 回中 */

/* $G 的 flags 位 */
#define GFLAG_VALID         0x01    /* bit0=1 才允许执行 */
#define GFLAG_FAULT         0x02    /* bit1=1 视觉侧故障 */

/* ---------- $V 跟踪帧 ---------- */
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

/* ---------- $G 打靶/绘图帧 ---------- */
typedef struct {
    uint16_t seq;
    uint8_t  mode;        /* MODE_TARGET / MODE_SINE / MODE_CIRCLE / MODE_HOME */
    int16_t  yaw_cdeg;    /* 绝对角度，0.01°，相对标定零点 */
    int16_t  pitch_cdeg;
    uint8_t  laser;       /* 0=灭 1=亮，直接驱动激光 */
    uint8_t  flags;       /* GFLAG_VALID / GFLAG_FAULT */
    uint32_t last_ms;
} gcode_frame_t;

/* ---------- 接口 ---------- */

/* 串口接收中断里调用：只搬字节，不做解析 */
void vision_rx_byte(uint8_t b);

/* 主循环里调用：解析一帧，返回 FRAME_V / FRAME_G / FRAME_NONE */
int  vision_poll(uint32_t now_ms);

/* 取最近一帧 $V。超时或无效返回 0 */
int  vision_get(vision_frame_t *out, uint32_t now_ms);

/* 取最近一帧 $G。超时 / flags.bit0=0 时返回 0 **且 out->laser 被强制清 0**，
 * 调用方必须用 out->laser 直接驱动激光，不要再自己"保持上一次"。 */
int  gcode_get(gcode_frame_t *out, uint32_t now_ms);

/* 供自测：清空内部状态 */
void vision_reset(void);

#endif /* VISION_PROTOCOL_H */