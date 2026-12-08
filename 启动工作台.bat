@echo off
rem 美妆带货智能体工作台 — Windows 一键启动（绿色便携包）
rem 双击即可：优先用自带的 runtime\python.exe（免装 Python），
rem 其次用本机 py / python。启动日志写 data\logs\startup.log，
rem 退出后窗口停留（防闪退），可看到报错再关。
chcp 65001 >nul
title 美妆带货智能体工作台
cd /d "%~dp0"
if not exist data\logs mkdir data\logs
set "LOG=data\logs\startup.log"
echo [%date% %time%] 启动工作台... >> "%LOG%"
set "PY="
if exist runtime\python.exe set "PY=runtime\python.exe"
if "%PY%"=="" (
  where py >nul 2>nul && set "PY=py -3"
)
if "%PY%"=="" (
  where python >nul 2>nul && set "PY=python"
)
if "%PY%"=="" (
  echo [错误] 未找到 Python：runtime\ 目录缺失，且本机未安装 Python。>> "%LOG%"
  echo.
  echo 未找到 Python！
  echo 1）联网后双击 tools\fetch_runtime.bat 可自动下载绿色运行时；
  echo 2）或重新下载包含 runtime\ 的完整绿色包。
  echo 详细日志：%LOG%
  pause
  exit /b 1
)
echo 使用解释器：%PY% >> "%LOG%"
echo 正在启动工作台（浏览器将自动打开，如未打开请看日志里的地址）...
echo 启动日志：%LOG%
%PY% run.py >> "%LOG%" 2>&1
set "ERR=%errorlevel%"
echo [%date% %time%] 服务已退出，退出码 %ERR% >> "%LOG%"
echo.
echo 服务已停止（退出码 %ERR%）。
echo 如无法打开页面，请查看日志：%LOG%
pause
