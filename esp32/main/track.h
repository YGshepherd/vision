#ifndef TRACK_H
#define TRACK_H

#include <stdint.h>

/* 轨迹：角度序列 + 激光位，按 100 Hz 编译好再逐帧发。
 *
 * 和视觉侧 Python 版本（vision/mission.py）的语义保持一致：
 * 帧里是**绝对角度**，下位机只管转过去，不做任何插值或预测。
 */

#define TRACK_RATE_HZ     100.0f
#define TRACK_MAX_FRAMES  1200

typedef struct
{
    float yaw;
    float pitch;
    uint8_t laser;
} track_frame_t;

typedef struct
{
    track_frame_t frames[TRACK_MAX_FRAMES];
    int count;
} track_plan_t;

/* 四点打靶的简化版：以原点为中心的方形四角，用来验链路和方向。
 *
 * half_deg  半边长（度），例如 5 表示 ±5°
 * travel_s  两点之间移动时间（手册里打靶整体 5 s，我们留足余量）
 * dwell_s   每点停留（规则要求 ≥0.2 s 且 <0.5 s）
 * lead_in_s 起步缓入时间（从原点走到第一个点，激光灭）
 *
 * 返回编译出的帧数，0 表示参数非法或装不下。 */
int track_build_square(track_plan_t *plan, float half_deg, float travel_s,
                       float dwell_s, float lead_in_s);

#endif