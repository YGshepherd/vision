#include "uart_link.h"

#include <stdio.h>
#include <string.h>

#include "driver/uart.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "link";

static link_stats_t s_stats;
static char s_line[128];
static size_t s_line_len;

static int hex_value(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

/* 取第 index 个逗号分隔字段（从 0 开始），返回指针并就地截断；越界返回 NULL。
 * 帧很小，这种写法比 strtok 省事，也不会破坏后续检查。 */
static char *field_at(char *body, int index)
{
    char *p = body;

    for (int i = 0; i < index; i++)
    {
        char *comma = strchr(p, ',');
        if (comma == NULL)
        {
            return NULL;
        }
        *comma = '\0';
        p = comma + 1;
    }
    return p;
}

static void handle_line(char *line)
{
    char *star;
    int expected;
    int i;
    uint8_t checksum = 0;

    if (line[0] != '$')
    {
        return;
    }

    star = strrchr(line, '*');
    if (star == NULL || strlen(star + 1) < 2)
    {
        return;
    }

    expected = (hex_value(star[1]) << 4) | hex_value(star[2]);
    if (expected < 0)
    {
        return;
    }

    for (i = 1; &line[i] < star; i++)
    {
        checksum ^= (uint8_t)line[i];
    }
    if (checksum != (uint8_t)expected)
    {
        s_stats.rx_bad++;
        return;
    }

    *star = '\0';

    if (line[1] == 'S' && line[2] == ',')
    {
        /* $S,seq,yaw,pitch,rx_ok,rx_err,last_g_seq,flags  (v2)
         * $S,seq,yaw,pitch,err_flags                      (v1，老下位机) */
        char *seq = field_at(&line[1], 1);
        char *yaw = field_at(&line[1], 2);
        char *pitch = field_at(&line[1], 3);
        char *f4 = field_at(&line[1], 4);
        char *f5 = field_at(&line[1], 5);
        char *f6 = field_at(&line[1], 6);
        char *f7 = field_at(&line[1], 7);

        if (seq != NULL && yaw != NULL && pitch != NULL)
        {
            s_stats.last_yaw_cdeg = (int16_t)strtol(yaw, NULL, 10);
            s_stats.last_pitch_cdeg = (int16_t)strtol(pitch, NULL, 10);
            s_stats.last_flags = (uint8_t)strtol(
                (f7 != NULL) ? f7 : ((f5 != NULL) ? f4 : "0"), NULL, 10);
            s_stats.rx_s++;
        }
        (void)f5;
        (void)f6;
    }
    else if (line[1] == 'K' && line[2] == ',')
    {
        s_stats.rx_k++;
    }
}

static void rx_task(void *arg)
{
    uint8_t ch;

    (void)arg;

    for (;;)
    {
        int n = uart_read_bytes(LINK_UART_PORT, &ch, 1, pdMS_TO_TICKS(100));
        if (n <= 0)
        {
            continue;
        }
        if (ch == '\n')
        {
            s_line[s_line_len] = '\0';
            if (s_line_len > 0)
            {
                s_stats.rx_lines++;
                handle_line(s_line);
            }
            s_line_len = 0;
            continue;
        }
        if (ch == '\r')
        {
            continue;
        }
        if (s_line_len < sizeof(s_line) - 1)
        {
            s_line[s_line_len++] = (char)ch;
        }
        else
        {
            s_line_len = 0;          /* 超长行直接丢，别让缓冲区溢出 */
        }
    }
}

void link_start(void)
{
    const uart_config_t cfg = {
        .baud_rate = LINK_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };

    ESP_ERROR_CHECK(uart_driver_install(LINK_UART_PORT, 2048, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(LINK_UART_PORT, &cfg));
    ESP_ERROR_CHECK(uart_set_pin(LINK_UART_PORT, LINK_UART_TX_GPIO,
                                 LINK_UART_RX_GPIO, UART_PIN_NO_CHANGE,
                                 UART_PIN_NO_CHANGE));

    xTaskCreate(rx_task, "link_rx", 3072, NULL, 10, NULL);

    ESP_LOGI(TAG, "UART%d %d 8N1  TX=GPIO%d RX=GPIO%d",
             LINK_UART_PORT, LINK_BAUD, LINK_UART_TX_GPIO, LINK_UART_RX_GPIO);
}

void link_send_g(uint16_t seq, uint8_t mode, float yaw_deg, float pitch_deg,
                 uint8_t laser)
{
    char frame[64];
    int body_len;
    uint8_t checksum = 0;
    int32_t yaw_cdeg = (int32_t)(yaw_deg * 100.0f);
    int32_t pitch_cdeg = (int32_t)(pitch_deg * 100.0f);

    /* $G,seq,mode,yaw_cdeg,pitch_cdeg,laser,flags*XX\r\n
     * flags bit0 = 本帧有效（下位机只认这一位为 1 的帧） */
    body_len = snprintf(frame, sizeof(frame), "G,%u,%u,%ld,%ld,%u,1",
                        (unsigned)seq, (unsigned)mode,
                        (long)yaw_cdeg, (long)pitch_cdeg, (unsigned)(laser & 1U));
    if (body_len <= 0 || body_len >= (int)sizeof(frame) - 6)
    {
        s_stats.tx_errors++;
        return;
    }

    for (int i = 0; i < body_len; i++)
    {
        checksum ^= (uint8_t)frame[i];
    }

    frame[body_len++] = '*';
    frame[body_len++] = "0123456789ABCDEF"[checksum >> 4];
    frame[body_len++] = "0123456789ABCDEF"[checksum & 0x0F];
    frame[body_len++] = '\r';
    frame[body_len++] = '\n';

    if (uart_write_bytes(LINK_UART_PORT, frame, body_len) != body_len)
    {
        s_stats.tx_errors++;
        return;
    }
    s_stats.tx_frames++;
}

void link_get_stats(link_stats_t *out)
{
    if (out != NULL)
    {
        *out = s_stats;
    }
}