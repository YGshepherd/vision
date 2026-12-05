/* ESP32-S3 上位机 —— 第一阶段：只验链路，不接摄像头。
 *
 * 目的：把「ESP32-S3 → 100 Hz `$G` → F407 云台」这条路先跑通，
 *       顺便把 `$S` / `$K` 上行收下来，确认双向都通。
 *
 * 跑起来的现象：云台按 左下→右下→右上→左上 走一个 ±5° 的方形，
 *               每个角停 0.25 s 并点亮激光（激光坏了就先看电机）。
 *
 * 下一阶段再替换 track_build_square()，换成视觉算出来的真实角度。
 */
#include <stdio.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "track.h"
#include "uart_link.h"

static const char *TAG = "vision";

/* 第一阶段的参数，按现场改 */
#define SQUARE_HALF_DEG   5.0f
#define TRAVEL_S          0.35f
#define DWELL_S           0.25f
#define LEAD_IN_S         0.30f
#define FRAME_MS          10                       /* 100 Hz */
#define CYCLE_IDLE_MS     3000                     /* 每轮之间歇 3 s */

static track_plan_t s_plan;

static void log_stats(void)
{
    link_stats_t st;

    link_get_stats(&st);
    ESP_LOGI(TAG, "发 %lu 帧(错 %lu) | 收 %lu 行: $S %lu, $K %lu, 校验错 %lu"
             " | 下位机实测 yaw %.2f° pitch %.2f° flags 0x%02X",
             (unsigned long)st.tx_frames, (unsigned long)st.tx_errors,
             (unsigned long)st.rx_lines, (unsigned long)st.rx_s,
             (unsigned long)st.rx_k, (unsigned long)st.rx_bad,
             st.last_yaw_cdeg / 100.0, st.last_pitch_cdeg / 100.0,
             (unsigned)st.last_flags);
}

void app_main(void)
{
    TickType_t last_wake;
    int frames;

    ESP_LOGI(TAG, "ESP32-S3 上位机 phase1（链路验证，无视觉）");
    ESP_LOGI(TAG, "方形 ±%.1f°  移动 %.2fs  停留 %.2fs  100 Hz",
             (double)SQUARE_HALF_DEG, (double)TRAVEL_S, (double)DWELL_S);

    link_start();

    frames = track_build_square(&s_plan, SQUARE_HALF_DEG, TRAVEL_S, DWELL_S,
                                LEAD_IN_S);
    if (frames <= 0)
    {
        ESP_LOGE(TAG, "轨迹编译失败");
        return;
    }
    ESP_LOGI(TAG, "轨迹 %d 帧 = %.2f s", frames,
             frames / (double)TRACK_RATE_HZ);

    for (;;)
    {
        last_wake = xTaskGetTickCount();

        for (int i = 0; i < frames; i++)
        {
            link_send_g((uint16_t)i, 1U, s_plan.frames[i].yaw,
                        s_plan.frames[i].pitch, s_plan.frames[i].laser);
            vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(FRAME_MS));
        }

        /* 收尾：保持最后一个角度但激光灭，别让光斑停在纸上 */
        for (int i = 0; i < 30; i++)
        {
            link_send_g((uint16_t)(frames + i), 1U,
                        s_plan.frames[frames - 1].yaw,
                        s_plan.frames[frames - 1].pitch, 0U);
            vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(FRAME_MS));
        }

        log_stats();
        vTaskDelay(pdMS_TO_TICKS(CYCLE_IDLE_MS));
    }
}