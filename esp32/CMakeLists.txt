cmake_minimum_required(VERSION 3.16)

# ESP32-S3 上位机（视觉）
# 构建请用 tools/build.cmd（或 python tools/idf_env.py <子命令>），
# 它绕开了 export.bat 的 LF 换行问题，详见 README.md。
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(vision_esp32)