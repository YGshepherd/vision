/* ESP32-S3 串口桥：UART(GPIO17/18) <-> USB CDC（USB-Serial-JTAG 外设）
 *
 * 为什么需要它：
 *   DR1 板子的内核没有 ch341 驱动，CH340 的波特率设不进去，
 *   所以没法用普通 USB-TTL 和 F407 通信。
 *   但板子内核自带 cdc_acm 驱动，标准 CDC 设备是免驱的。
 *   ESP32-S3 的 USB-Serial-JTAG 外设正好就是一个标准 CDC-ACM 设备。
 *
 * 接线：
 *   F407 USART1 TX  ──> ESP32-S3 GPIO18 (RX)
 *   F407 USART1 RX  <── ESP32-S3 GPIO17 (TX)
 *   GND             ──── GND
 *   ESP32-S3 USB    ──> DR1 板子的 USB 口（中间可以过 Hub）
 *
 * 板子上应该看到：
 *   /dev/ttyACM0   （cdc_acm 驱动，免装、无波特率问题）
 *
 * 日志走 UART0（GPIO43/44），不干扰 USB 数据流。
 */
#include <stdint.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "driver/usb_serial_jtag.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

/* ---- 接线与速率，按实际改 ---- */
#define BRIDGE_UART      UART_NUM_1
#define BRIDGE_TX_GPIO   GPIO_NUM_17     /* ESP32-S3 TX -> F407 RX */
#define BRIDGE_RX_GPIO   GPIO_NUM_18     /* ESP32-S3 RX <- F407 TX */
#define BRIDGE_BAUD      115200

#define BUF_SZ           1024
#define WAIT_MS          20

static const char *TAG = "bridge";

/* UART -> USB：F407 的 $S / $K 上行，转发给 DR1 */
static void uart_to_usb_task(void *arg)
{
    uint8_t buf[BUF_SZ];
    uint32_t bytes = 0;
    for (;;) {
        int n = uart_read_bytes(BRIDGE_UART, buf, sizeof(buf), pdMS_TO_TICKS(WAIT_MS));
        if (n > 0) {
            usb_serial_jtag_write_bytes(buf, n, pdMS_TO_TICKS(100));
            bytes += (uint32_t)n;
            if ((bytes & 0x3FF) < (uint32_t)n) {      /* 每 1 KB 打一行，别刷屏 */
                ESP_LOGD(TAG, "u->usb %u B", (unsigned)bytes);
            }
        }
    }
}

/* USB -> UART：DR1 的 $G 下行，转发给 F407 */
static void usb_to_uart_task(void *arg)
{
    uint8_t buf[BUF_SZ];
    for (;;) {
        int n = usb_serial_jtag_read_bytes(buf, sizeof(buf), pdMS_TO_TICKS(WAIT_MS));
        if (n > 0) {
            uart_write_bytes(BRIDGE_UART, (const char *)buf, n);
        }
    }
}

void app_main(void)
{
    const uart_config_t cfg = {
        .baud_rate = BRIDGE_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };

    ESP_ERROR_CHECK(uart_driver_install(BRIDGE_UART, BUF_SZ * 2, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(BRIDGE_UART, &cfg));
    ESP_ERROR_CHECK(uart_set_pin(BRIDGE_UART, BRIDGE_TX_GPIO, BRIDGE_RX_GPIO,
                                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));

    usb_serial_jtag_driver_config_t usb_cfg = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_cfg));

    ESP_LOGI(TAG, "bridge up: UART%d TX=%d RX=%d @%d <-> USB CDC",
             BRIDGE_UART, BRIDGE_TX_GPIO, BRIDGE_RX_GPIO, BRIDGE_BAUD);

    xTaskCreate(uart_to_usb_task, "uart2usb", 4096, NULL, 10, NULL);
    xTaskCreate(usb_to_uart_task, "usb2uart", 4096, NULL, 10, NULL);
}