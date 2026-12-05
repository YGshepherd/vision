@echo off
REM ESP32-S3 上位机构建入口
REM
REM 为什么不直接 call export.bat：ESP-IDF 是 git 拉下来的，.bat 全是 LF 换行，
REM CMD 只认 CRLF，会报 "cannot find the batch label specified - ..."。
REM tools\idf_env.py 用 Python 直接配环境变量再调 idf.py，绕开这个问题。
REM
REM 另外：xtensa 工具链不认非 ASCII 路径，工程必须放在纯英文目录下
REM （这条就是当初把 视觉学习 改名成 vision 的原因）。
REM
REM 用法：
REM   build.cmd set-target esp32s3
REM   build.cmd build
REM   build.cmd -p COM8 flash monitor
REM   build.cmd fullclean

setlocal
set "PY=E:\ESP32\ESP-IDF\v6.1\Tools\python\v6.1\venv\Scripts\python.exe"

if not exist "%PY%" (
    echo [x] 找不到 IDF 的 Python: %PY%
    echo     改 build.cmd 里的 PY，或先装 ESP-IDF 工具链
    exit /b 1
)

pushd "%~dp0"
"%PY%" "%~dp0tools\idf_env.py" %*
set "RC=%errorlevel%"
popd
exit /b %RC%