@echo off
cd /d "%~dp0"
.\runtime\python.exe tools\remote_test_ctl.py reload
pause
