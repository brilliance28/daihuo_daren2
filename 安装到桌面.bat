@echo off
cd /d "%~dp0"
if exist "runtime\python.exe" (
    runtime\python.exe install.py
) else (
    python install.py
)
pause
