@echo off
rem Windows 端重建绿色运行时（runtime\ 缺失或损坏时双击）
cd /d "%~dp0\.."
powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch_runtime.ps1
pause
