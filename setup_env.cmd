@echo off
rem Build/repair the venv (bypasses PowerShell execution policy)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1"
exit /b %ERRORLEVEL%