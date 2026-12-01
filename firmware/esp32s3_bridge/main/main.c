/*
 * ESP32-S3 WiFi ↔ UART 中转板
 *
 * 链路：电脑(视觉, 摄像头接电脑) --WiFi/UDP--> ESP32-S3 --UART2--> STM32F407
 *       STM32F407 --UART2--> ESP32-S3 --WiFi/UDP--> 电脑(用于标定延时/判断到位)
 *
 * 为什么不在 ESP32 上接摄像头：
 *   这块板子的 USB1/USB2 只有供电、没有数据线，UVC 摄像头接不上；
 *   而且 ESP32-S3 的 USB 主机不支持等时传输，多数免驱摄像头本来也跑不起来。
 *   所以摄像头留在电脑，ESP32 只做"无线的串口延长线"——数据量只有 4.5 kB/s，非常稳。
 *
 * 接线（板子丝印 → GPIO）：
 *   UART2_RX  18 → GPIO10   ← 接 STM32 的 TX
 *   UART2_TX  19 → GPIO11   → 接 STM32 的 RX
 *   GND       40/41         ↔ 接 STM32 的 GND（必须共地）
 *
 * 注意：不要用 UART0（丝印 36/37）接 STM32。
 *   我们的 COM8 能和外置 ESP32 握手，说明板载 CH340 就挂在 UART0 上，
 *   再把 STM32 的 TX 并到 36 脚，两个输出会打架。
 *
 * WiFi 默认开热点（IP 固定 192.168.4.1），电脑连上去后直接发 UDP 即可。
 * 想改成连路由器/电脑热点：把 WIFI_USE_AP 改成 0，填 STA_SSID/STA_PASS。
 */
#include <string.h>
#include <stdio.h>
#include <stdlib.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/event_groups.h"

#include "esp_system.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "nvs_flash.h"
#include "driver/uart.h"
#include "lwip/sockets.h"
#include "lwip/inet.h"
#include <sys/select.h>

static const char *TAG = "bridge";

/* ---------------- 可改配置 ---------------- */
#define WIFI_USE_AP      1                 /* 1=自己开热点  0=连已有 WiFi */
#define AP_SSID          "CAR-VISION"
#define AP_PASS          "12345678"
#define AP_CHANNEL       6
#define AP_MAX_CONN      4

#define STA_SSID         "YOUR_SSID"
#define STA_PASS         "YOUR_PASSWORD"

#define UART_PORT        UART_NUM_2
#define UART_TX_GPIO     11                /* 板子丝印 TX2 = 19 脚 */
#define UART_RX_GPIO     10                /* 板子丝印 RX2 = 18 脚 */
#define UART_BAUD        115200

#define PORT_V           5001              /* 收 $V（跟踪，50 Hz） */
#define PORT_G           5002              /* 收 $G（打靶/绘图，100 Hz） */
#define PORT_UPLINK      5003              /* 发 $S 给电脑 */

#define PC_MAX_FRAME     256               /* 单帧最长字节数，超过直接丢 */
#define STATS_PERIOD_MS  2000

static EventGroupHandle_t s_evt;
#define WIFI_CONNECTED_BIT BIT0
static int s_udp_v = -1, s_udp_g = -1, s_udp_up = -1;
static struct sockaddr_in s_peer;
static volatile int s_have_peer = 0;
static volatile uint32_t s_rx_v, s_rx_g, s_to_stm, s_from_stm, s_bad;

/* ---------------- WiFi ---------------- */
static void wifi_event_handler(void *arg, esp_event_base_t base,
                               int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        ESP_LOGW(TAG, "WiFi 断开，重连中…");
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *ev = (ip_event_got_ip_t *)data;
        ESP_LOGI(TAG, "拿到 IP：" IPSTR, IP2STR(&ev->ip_info.ip));
        xEventGroupSetBits(s_evt, WIFI_CONNECTED_BIT);
    }
}

static void wifi_start(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    s_evt = xEventGroupCreate();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID,
                                               &wifi_event_handler, NULL));

#if WIFI_USE_AP
    esp_netif_t *ap = esp_netif_create_default_wifi_ap();
    wifi_config_t wc = { 0 };
    strncpy((char *)wc.ap.ssid, AP_SSID, sizeof(wc.ap.ssid) - 1);
    wc.ap.ssid_len = strlen(AP_SSID);
    wc.ap.channel = AP_CHANNEL;
    wc.ap.max_connection = AP_MAX_CONN;
    wc.ap.authmode = WIFI_AUTH_WPA2_PSK;
    strncpy((char *)wc.ap.password, AP_PASS, sizeof(wc.ap.password) - 1);
    if (strlen(AP_PASS) < 8) {
        wc.ap.authmode = WIFI_AUTH_OPEN;      /* 密码短于 8 位只能开开放网络 */
    }
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());

    esp_netif_ip_info_t ip;
    esp_netif_get_ip_info(ap, &ip);
    ESP_LOGI(TAG, "热点已开启：SSID=%s  密码=%s  IP=" IPSTR,
             AP_SSID, AP_PASS, IP2STR(&ip.ip));
    ESP_LOGI(TAG, "电脑连上后，UDP 发到 " IPSTR ":%d(或 %d)",
             IP2STR(&ip.ip), PORT_V, PORT_G);
#else
    esp_netif_create_default_wifi_sta();
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                               &wifi_event_handler, NULL));
    wifi_config_t wc = { 0 };
    strncpy((char *)wc.sta.ssid, STA_SSID, sizeof(wc.sta.ssid) - 1);
    strncpy((char *)wc.sta.password, STA_PASS, sizeof(wc.sta.password) - 1);
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());
    xEventGroupWaitBits(s_evt, WIFI_CONNECTED_BIT, pdFALSE, pdTRUE, portMAX_DELAY);
#endif
}

/* ---------------- UDP ---------------- */
static int udp_open(int port)
{
    int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (s < 0) {
        ESP_LOGE(TAG, "socket 创建失败");
        return -1;
    }
    struct sockaddr_in a = { 0 };
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    a.sin_port = htons(port);
    if (bind(s, (struct sockaddr *)&a, sizeof(a)) < 0) {
        ESP_LOGE(TAG, "绑定 UDP %d 失败", port);
        close(s);
        return -1;
    }
    return s;
}

/** 只放行看起来像协议帧的数据，避免把杂包灌给 STM32。 */
static int looks_like_frame(const uint8_t *buf, int n)
{
    if (n < 8 || n > PC_MAX_FRAME) return 0;
    if (buf[0] != '$') return 0;
    for (int i = 1; i < n; i++) {
        if (buf[i] == '*') return 1;
    }
    return 0;
}

/* ---------------- UART ---------------- */
static void uart_start(void)
{
    uart_config_t uc = {
        .baud_rate = UART_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_driver_install(UART_PORT, 4096, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(UART_PORT, &uc));
    ESP_ERROR_CHECK(uart_set_pin(UART_PORT, UART_TX_GPIO, UART_RX_GPIO,
                                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_LOGI(TAG, "UART%d 就绪：TX=GPIO%d RX=GPIO%d @%d",
             UART_PORT, UART_TX_GPIO, UART_RX_GPIO, UART_BAUD);
}

/* ---------------- 主循环 ---------------- */
static void bridge_task(void *arg)
{
    uint8_t buf[PC_MAX_FRAME + 1];
    TickType_t last_stats = xTaskGetTickCount();

    for (;;) {
        fd_set rfds;
        FD_ZERO(&rfds);
        int maxfd = s_udp_v;
        FD_SET(s_udp_v, &rfds);
        if (s_udp_g >= 0) {
            FD_SET(s_udp_g, &rfds);
            if (s_udp_g > maxfd) maxfd = s_udp_g;
        }
        struct timeval tv = { .tv_sec = 0, .tv_usec = 20000 };   /* 20 ms */

        int n = select(maxfd + 1, &rfds, NULL, NULL, &tv);
        if (n > 0) {
            int ports[2] = { s_udp_v, s_udp_g };
            for (int k = 0; k < 2; k++) {
                int s = ports[k];
                if (s < 0 || !FD_ISSET(s, &rfds)) continue;
                struct sockaddr_in from;
                socklen_t fl = sizeof(from);
                int r = recvfrom(s, buf, sizeof(buf), 0,
                                 (struct sockaddr *)&from, &fl);
                if (r <= 0) continue;

                /* 记住最后一个发过帧的电脑地址，回传 $S 用 */
                s_peer = from;
                s_have_peer = 1;

                if (!looks_like_frame(buf, r)) {
                    s_bad++;
                    continue;
                }
                uart_write_bytes(UART_PORT, (const char *)buf, r);
                s_to_stm++;
                if (k == 0) s_rx_v++; else s_rx_g++;
            }
        }

        /* STM32 → ESP32 的数据原样回传电脑（$S 等） */
        size_t avail = 0;
        uart_get_buffered_data_len(UART_PORT, &avail);
        if (avail > 0) {
            if (avail > sizeof(buf)) avail = sizeof(buf);
            int r = uart_read_bytes(UART_PORT, buf, avail, 0);
            if (r > 0) {
                s_from_stm++;
                if (s_have_peer && s_udp_up >= 0) {
                    struct sockaddr_in dst = s_peer;
                    dst.sin_port = htons(PORT_UPLINK);
                    sendto(s_udp_up, buf, r, 0,
                           (struct sockaddr *)&dst, sizeof(dst));
                }
            }
        }

        TickType_t now = xTaskGetTickCount();
        if ((now - last_stats) * portTICK_PERIOD_MS >= STATS_PERIOD_MS) {
            last_stats = now;
            ESP_LOGI(TAG, "$V %u  $G %u  转发STM32 %u  回传电脑 %u  丢弃 %u",
                     (unsigned)s_rx_v, (unsigned)s_rx_g,
                     (unsigned)s_to_stm, (unsigned)s_from_stm, (unsigned)s_bad);
            s_rx_v = s_rx_g = s_to_stm = s_from_stm = s_bad = 0;
        }
    }
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    ESP_LOGI(TAG, "ESP32-S3 视觉中转板启动");
    uart_start();
    wifi_start();

    s_udp_v = udp_open(PORT_V);
    s_udp_g = udp_open(PORT_G);
    s_udp_up = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);   /* 回传专用，别每次新建 */
    if (s_udp_v < 0 || s_udp_g < 0 || s_udp_up < 0) {
        ESP_LOGE(TAG, "UDP 端口打开失败，检查是否被占用");
        return;
    }
    ESP_LOGI(TAG, "UDP 就绪：%d / %d，回传 %d", PORT_V, PORT_G, PORT_UPLINK);

    xTaskCreate(bridge_task, "bridge", 4096, NULL, 6, NULL);
}