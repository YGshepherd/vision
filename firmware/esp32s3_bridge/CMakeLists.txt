# ESP32-S3 视觉中转板（WiFi ↔ UART）
# 用法：
#   cd firmware/esp32s3_bridge
#   idf.py set-target esp32s3
#   idf.py -p COM8 build flash monitor
cmake_minimum_required(VERSION 3.22)

add_compile_options(-fdiagnostics-color=always)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(esp32s3_bridge)