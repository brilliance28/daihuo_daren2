#!/bin/bash
# 美妆带货智能体工作台 — macOS 安装到桌面
#
# 作用：把工作台安装到「个人/应用程序」，并在桌面生成一个可双击的 .app 图标。
# 首次使用：右键本文件 →「打开」（绕过未签名提示），或终端执行：
#   chmod +x 安装到桌面.command && ./安装到桌面.command
set -u

cd "$(dirname "$0")" || exit 1
SRC="$(pwd)"
APP_NAME="美妆带货智能体工作台"
APP_HOME="$HOME/Applications/$APP_NAME"
BUNDLE="$APP_HOME/$APP_NAME.app"
DESK_DIR="$HOME/Desktop"
LOG="$APP_HOME/data/logs/install.log"

say() { printf '%s\n' "$*"; }
pause() { printf '按回车关闭窗口...'; read -r _ || true; }

say ""
say "  正在安装「$APP_NAME」到桌面（macOS）..."
say ""

# ---------- 1. 找 Python 3.10+ ----------
PY=""
for c in python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1; then
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
      PY="$c"; break
    fi
  fi
done

if [ -z "$PY" ]; then
  say "  [需要一步准备] 这台 Mac 还没装 Python 3.10 或更高版本。"
  say ""
  say "  工作台依赖 Python 运行环境，装一次即可（约 60MB，5 分钟）："
  say "    1) 打开官网下载 macOS 安装包：https://www.python.org/downloads/macos/"
  say "    2) 双击 .pkg 一路继续安装"
  say "    3) 装完重新双击本文件"
  say ""
  say "  已为你打开下载页…"
  open "https://www.python.org/downloads/macos/" >/dev/null 2>&1 || true
  pause
  exit 1
fi
say "  运行环境：$PY ($("$PY" -V 2>&1))"

# ---------- 2. 复制程序到 ~/Applications ----------
mkdir -p "$HOME/Applications"
mkdir -p "$APP_HOME/data/logs"

# 保留既有 data/（里面有数据库、API Key、历史记录），只更新程序文件
if command -v rsync >/dev/null 2>&1; then
  rsync -a \
    --exclude 'data' --exclude '.venv' --exclude '__pycache__' \
    --exclude 'dist' --exclude '.workbuddy' --exclude '*.pyc' \
    --exclude '.DS_Store' \
    "$SRC"/ "$APP_HOME"/ || { say "  [错误] 复制文件失败"; pause; exit 1; }
else
  (cd "$SRC" && tar -cf - \
      --exclude='./data' --exclude='./.venv' --exclude='__pycache__' \
      --exclude='./dist' --exclude='./.workbuddy' --exclude='*.pyc' .) \
    | (cd "$APP_HOME" && tar -xf -) || { say "  [错误] 复制文件失败"; pause; exit 1; }
fi
say "  程序已安装到：$APP_HOME"

# ---------- 3. 依赖环境（首次或 Python 版本变化时重建）----------
VENV="$APP_HOME/.venv"
NEED_VENV=0
if [ ! -x "$VENV/bin/python" ]; then
  NEED_VENV=1
else
  CUR="$("$VENV/bin/python" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo "0")"
  WANT="$("$PY" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
  [ "$CUR" = "$WANT" ] || NEED_VENV=1
fi

if [ "$NEED_VENV" = "1" ]; then
  say "  首次运行：创建运行环境并安装依赖（需要联网，约 1-3 分钟）…"
  rm -rf "$VENV"
  "$PY" -m venv "$VENV" || { say "  [错误] 创建虚拟环境失败"; pause; exit 1; }
  "$VENV/bin/python" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
  if ! "$VENV/bin/python" -m pip install -q -r "$APP_HOME/requirements.txt"; then
    say "  [错误] 依赖安装失败，通常是网络问题。"
    say "         请连上网后重新双击本文件；或设置国内镜像后重试："
    say "         $VENV/bin/python -m pip install -r \"$APP_HOME/requirements.txt\" -i https://pypi.tuna.tsinghua.edu.cn/simple"
    pause
    exit 1
  fi
  say "  依赖安装完成"
else
  say "  运行环境已就绪（复用现有 .venv）"
fi

# ---------- 4. 生成 .app 包 ----------
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"

cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>美妆带货智能体工作台</string>
  <key>CFBundleDisplayName</key><string>美妆带货智能体工作台</string>
  <key>CFBundleIdentifier</key><string>com.workbench.beauty</string>
  <key>CFBundleVersion</key><string>1.0.0</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>launch</string>
  <key>CFBundleIconFile</key><string>app_icon</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSUIElement</key><false/>
  <key>NSHumanReadableCopyright</key><string>美妆带货智能体工作台</string>
</dict>
</plist>
PLIST

cat > "$BUNDLE/Contents/MacOS/launch" <<'LAUNCH'
#!/bin/bash
# .app 启动器：切到程序目录，用自带 .venv 跑 run.py
BUNDLE_DIR="$(cd "$(dirname "$0")/../.." && pwd)"   # .../xxx.app
APP_DIR="$(cd "$BUNDLE_DIR/.." && pwd)"             # xxx.app 所在目录 = 程序根目录
cd "$APP_DIR" || exit 1
mkdir -p data/logs
LOG="data/logs/startup.log"
printf '\n[%s] 从 .app 启动\n' "$(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG"
exec ./.venv/bin/python run.py >> "$LOG" 2>&1
LAUNCH
chmod +x "$BUNDLE/Contents/MacOS/launch"

if [ -f "$APP_HOME/app_icon.icns" ]; then
  cp -f "$APP_HOME/app_icon.icns" "$BUNDLE/Contents/Resources/app_icon.icns"
fi

# 清掉从压缩包继承的隔离属性，避免双击被 Gatekeeper 拦
xattr -cr "$BUNDLE" >/dev/null 2>&1 || true

# ---------- 5. 桌面图标 ----------
mkdir -p "$DESK_DIR"
LINK="$DESK_DIR/$APP_NAME.app"
rm -f "$LINK" 2>/dev/null || true
ln -s "$BUNDLE" "$LINK"

# 让 Finder 立刻刷新图标缓存
touch "$BUNDLE" >/dev/null 2>&1 || true

# ---------- 6. 完成 ----------
{
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 安装完成：$BUNDLE"
} >> "$LOG" 2>/dev/null || true

say ""
say "  ================================================"
say "    安装完成！"
say ""
say "    桌面已生成「$APP_NAME」图标，双击即可启动，"
say "    浏览器会自动打开工作台页面。"
say ""
say "    首次使用：admin / admin123（登录后强制改密码）"
say "    如桌面图标显示白纸：右键图标 →「显示原身」→ 打开一次即可刷新。"
say ""
say "    卸载：删除桌面图标 + 删除 ~/Applications/$APP_NAME"
say "    安装目录：$APP_HOME"
say "  ================================================"
say ""
pause
