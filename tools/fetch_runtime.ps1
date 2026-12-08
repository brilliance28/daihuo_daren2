# Windows 端重建绿色运行时：下载 embeddable Python + 安装依赖
# 用法：右键 PowerShell → 以管理员身份运行，或双击 tools\fetch_runtime.bat
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$runtime = Join-Path $root "runtime"
$pyVersion = "3.12.8"
$zipUrl = "https://www.python.org/ftp/python/$pyVersion/python-$pyVersion-embed-amd64.zip"
$tmp = Join-Path $env:TEMP "wb-runtime.zip"
Write-Host "下载 embeddable Python $pyVersion ..."
Invoke-WebRequest -Uri $zipUrl -OutFile $tmp -UseBasicParsing
if (Test-Path $runtime) { Remove-Item -Recurse -Force $runtime }
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
Expand-Archive -Path $tmp -DestinationPath $runtime -Force
Remove-Item $tmp -Force
# 启用 site-packages + site 模块
@("python312.zip", ".", "Lib\site-packages", "import site") | Out-File -Encoding ascii (Join-Path $runtime "python312._pth")
Write-Host "下载 get-pip.py ..."
Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile (Join-Path $runtime "get-pip.py") -UseBasicParsing
Write-Host "安装 pip ..."
& (Join-Path $runtime "python.exe") (Join-Path $runtime "get-pip.py")
Write-Host "安装项目依赖 ..."
& (Join-Path $runtime "python.exe") -m pip install -r (Join-Path $root "requirements.txt")
Write-Host ""
Write-Host "绿色运行时已就绪，双击 启动工作台.bat 即可使用。"
Read-Host "按回车退出"
