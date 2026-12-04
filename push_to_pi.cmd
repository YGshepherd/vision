@echo off
REM Push project to Orange Pi. Execution policy blocks .ps1 here, so route through this.
REM   push_to_pi.cmd -PiAddr 192.168.1.50
REM   push_to_pi.cmd -PiAddr 192.168.1.50 -DryRun
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\push_to_pi.ps1" %*