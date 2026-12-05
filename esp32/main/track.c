#include "track.h"

#include <math.h>

static void push(track_plan_t *plan, float yaw, float pitch, uint8_t laser)
{
    if (plan->count < TRACK_MAX_FRAMES)
    {
        plan->frames[plan->count].yaw = yaw;
        plan->frames[plan->count].pitch = pitch;
        plan->frames[plan->count].laser = laser;
        plan->count++;
    }
}

/* 从 (y0,p0) 线性走到 (y1,p1)，seg_s 秒，逐帧写入 */
static void push_travel(track_plan_t *plan, float y0, float p0,
                        float y1, float p1, float seg_s)
{
    int n = (int)(seg_s * TRACK_RATE_HZ + 0.5f);

    if (n < 1)
    {
        n = 1;
    }
    for (int i = 1; i <= n; i++)
    {
        float t = (float)i / (float)n;
        push(plan, y0 + (y1 - y0) * t, p0 + (p1 - p0) * t, 0U);
    }
}

/* 停在 (y,p)，hold_s 秒，激光亮 */
static void push_dwell(track_plan_t *plan, float y, float p, float hold_s)
{
    int n = (int)(hold_s * TRACK_RATE_HZ + 0.5f);

    if (n < 1)
    {
        n = 1;
    }
    for (int i = 0; i < n; i++)
    {
        push(plan, y, p, 1U);
    }
}

int track_build_square(track_plan_t *plan, float half_deg, float travel_s,
                       float dwell_s, float lead_in_s)
{
    float corners[4][2];
    float cur_y = 0.0f;
    float cur_p = 0.0f;

    if (plan == NULL || half_deg <= 0.0f || travel_s <= 0.0f || dwell_s <= 0.0f)
    {
        return 0;
    }

    plan->count = 0;

    /* 顺序和赛题一致：左下 → 右下 → 右上 → 左上（P1→P2→P3→P4） */
    corners[0][0] = -half_deg; corners[0][1] = -half_deg;
    corners[1][0] =  half_deg; corners[1][1] = -half_deg;
    corners[2][0] =  half_deg; corners[2][1] =  half_deg;
    corners[3][0] = -half_deg; corners[3][1] =  half_deg;

    /* 起步缓入：激光先灭着走过去，避免起点拖线 */
    push_travel(plan, cur_y, cur_p, corners[0][0], corners[0][1], lead_in_s);
    cur_y = corners[0][0];
    cur_p = corners[0][1];

    for (int i = 0; i < 4; i++)
    {
        if (i > 0)
        {
            push_travel(plan, cur_y, cur_p, corners[i][0], corners[i][1],
                        travel_s);
            cur_y = corners[i][0];
            cur_p = corners[i][1];
        }
        push_dwell(plan, cur_y, cur_p, dwell_s);
    }

    return plan->count;
}