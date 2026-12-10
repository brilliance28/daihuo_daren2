@echo off
chcp 65001 >nul
cd /d "D:\WorkBuddy蝉妈妈项目"

echo ==================================================
echo   整套项目同步推送至 GitHub (brilliance28/daihuo_daren)
echo ==================================================
echo.

git status -sb
echo.

set /p COMMIT_MSG="请输入本次提交说明（直接回车使用默认说明）: "
if "%COMMIT_MSG%"=="" set "COMMIT_MSG=chore: 同步项目代码、文档与开发记录"

git add -A

git diff --cached --quiet
if %errorlevel% equ 0 (
    echo [提示] 没有检测到新的可提交改动。
    pause
    exit /b 0
)

git commit -m "%COMMIT_MSG%"
if %errorlevel% neq 0 (
    echo [错误] git commit 失败，请检查上方提示。
    pause
    exit /b 1
)

git push origin main
if %errorlevel% neq 0 (
    echo [错误] git push 失败，请检查网络或 Git 凭据。
    pause
    exit /b 1
)

echo.
echo [完成] 已将当前项目改动完整推送至 origin/main！
git status -sb
pause