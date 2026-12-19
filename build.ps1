param(
    [string]$Python = (Join-Path $PSScriptRoot ".venv\Scripts\python.exe")
)

$ErrorActionPreference = "Stop"
$icon = Join-Path $PSScriptRoot "assets\PixelBarLyrics.ico"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "未找到 Python：$Python"
}

& $Python -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot "requirements-build.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install build requirements." }

# Some Python builds load a CA distrust list next to ssl.py on every HTTPS request.
# Freeze that file alongside ssl.py when present, leaving stock Python unchanged.
$sslData = @()
$sslPolicy = & $Python -c "import pathlib, ssl; ssl.create_default_context(); print(pathlib.Path(ssl.__file__).with_name('codex-rejected-cas.pem'))"
if ($LASTEXITCODE -ne 0) { throw "Unable to initialize Python TLS." }
if (Test-Path -LiteralPath $sslPolicy -PathType Leaf) {
    $sslData = @("--add-data", "${sslPolicy};.")
}

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --noconsole `
    --onedir `
    --name PixelBarLyrics `
    --icon $icon `
    --add-data "${icon};assets" `
    @sslData `
    --collect-all winrt `
    --collect-all winrt_runtime `
    --hidden-import winrt.windows.foundation `
    --hidden-import winrt.windows.foundation.collections `
    --hidden-import winrt.windows.media `
    --hidden-import winrt.windows.media.control `
    --hidden-import winrt.windows.media.core `
    --hidden-import winrt.windows.media.playback `
    --hidden-import winrt.windows.storage `
    --hidden-import winrt.windows.storage.streams `
    --hidden-import winrt.windows.devices.enumeration `
    --hidden-import winrt.windows.devices.bluetooth `
    --hidden-import winrt.windows.devices.bluetooth.advertisement `
    --hidden-import winrt.windows.devices.bluetooth.genericattributeprofile `
    (Join-Path $PSScriptRoot "app.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
if ($sslData.Count -and -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\PixelBarLyrics\_internal\codex-rejected-cas.pem"))) {
    throw "Missing Python TLS data in the packaged application."
}

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "README.md") -Destination (Join-Path $PSScriptRoot "dist\PixelBarLyrics\README.md") -Force
Write-Host "构建完成：$PSScriptRoot\dist\PixelBarLyrics\PixelBarLyrics.exe"
