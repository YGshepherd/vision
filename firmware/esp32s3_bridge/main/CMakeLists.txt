idf_component_register(
    SRCS "main.c"
    INCLUDE_DIRS "."
    # IDF v6 把 driver 拆成了 esp_driver_* 系列：
    # driver/uart.h 现在由 esp_driver_uart 提供，只写 driver 会报 No such file
    REQUIRES driver esp_driver_uart esp_wifi esp_netif esp_event nvs_flash lwip
)