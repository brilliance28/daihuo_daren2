@echo off
cd /d "%~dp0"
if not exist data\logs mkdir data\logs
set "LOG=data\logs\startup.log"
echo [%date% %time%] Starting... >> "%LOG%"
set "PY=runtime\python.exe"
if not exist "%PY%" (
  where py >nul 2>nul && set "PY=py -3"
)
if not exist "%PY%" (
  where python >nul 2>nul && set "PY=python"
)
if not exist "%PY%" (
  echo [ERROR] Python not found >> "%LOG%"
  pause
  exit /b 1
)
echo Using: %PY% >> "%LOG%"
%PY% run.py >> "%LOG%" 2>&1
set "ERR=%errorlevel%"
echo [%date% %time%] Exited with code %ERR% >> "%LOG%"
echo.
echo Server stopped (code %ERR%). Check log: %LOG%
pause
