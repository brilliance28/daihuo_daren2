#!/bin/bash
# 美妆带货智能体工作台 — macOS 一键启动
# 首次使用：右键本文件 → 打开（绕过未签名拦截）；或终端执行：
#   xattr -d com.apple.quarantine "启动工作台.command"
cd "$(dirname "$0")"
mkdir -p data/logs
LOG="data/logs/startup.log"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 启动工作台..." >> "$LOG"
if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请先安装 Python 3.12："
  echo "  官网 https://www.python.org/downloads/ 或 brew install python@3.12"
  read -p "按回车退出"
  exit 1
fi
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null || {
  echo "需要 Python 3.10 或更高版本，当前：$(python3 --version)"
  read -p "按回车退出"
  exit 1
}
if [ ! -d .venv ]; then
  echo "首次运行：创建虚拟环境并安装依赖（需联网一次）..."
  python3 -m venv .venv || { echo "创建虚拟环境失败"; read -p "按回车退出"; exit 1; }
  .venv/bin/python -m pip install -q -r requirements.txt || {
    echo "依赖安装失败，请检查网络后重试"; read -p "按回车退出"; exit 1; }
fi
echo "正在启动工作台（浏览器将自动打开，如未打开请看日志里的地址）..."
echo "启动日志：$LOG"
.venv/bin/python run.py 2>&1 | tee -a "$LOG"
echo ""
echo "服务已停止。日志见 $LOG"
read -p "按回车关闭窗口"
