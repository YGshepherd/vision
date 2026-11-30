@echo off
rem Run any script with the project venv (cmd version, no execution-policy issue)
rem   run.cmd scripts\run_camera.py --index 0
rem   run.cmd scripts\selftest.py
setlocal
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [x] .venv not found. Run setup_env.cmd first.
    exit /b 1
)
if "%~1"=="" (
    echo Usage: run.cmd scripts\run_camera.py --index 0
    exit /b 1
)
"%PY%" %*
exit /b %ERRORLEVEL%