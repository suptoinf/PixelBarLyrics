$ErrorActionPreference = "Stop"

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "未找到 .venv。请先创建 Python 3.11+ 虚拟环境并安装 requirements.txt。"
}

& $python (Join-Path $PSScriptRoot "app.py")
