# -*- coding: utf-8 -*-
# 一键打包脚本：将 app.py、core.py 与 bin\samloader.exe + 官方最小化 ADB 打包为单个 Windows 可执行文件

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$BinDir = Join-Path $Root 'bin'
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null

# 1. 确保 bin\samloader.exe 存在
$SamloaderExe = Join-Path $BinDir 'samloader.exe'
if (-not (Test-Path $SamloaderExe)) {
    Write-Host '未检测到 bin\samloader.exe，正在从 topjohnwu/samloader-rs Releases 下载最新 Windows x64 版本...' -ForegroundColor Cyan
    $rel = Invoke-RestMethod -Uri 'https://api.github.com/repos/topjohnwu/samloader-rs/releases/latest' -Headers @{ 'User-Agent' = 'SamsungU1FlasherBuilder' }
    $asset = $rel.assets | Where-Object { $_.name -match 'windows.*(x86_64|x64|amd64)' } | Select-Object -First 1
    if (-not $asset) { throw '未在 GitHub Releases 找到 Windows x64 构建产物' }
    $zipPath = Join-Path $BinDir $asset.name
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zipPath
    Expand-Archive -Path $zipPath -DestinationPath $BinDir -Force
    Remove-Item $zipPath -Force
    $found = Get-ChildItem -Path $BinDir -Filter '*samloader*.exe' -Recurse | Select-Object -First 1
    if (-not $found) { throw '解压后未找到 samloader.exe' }
    if ($found.FullName -ne $SamloaderExe) {
        Copy-Item $found.FullName $SamloaderExe -Force
    }
}

# 2. 确保 bin\adb.exe 及其两个必需 DLL 存在
$AdbFiles = @('adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll')
$NeedAdb = $false
foreach ($f in $AdbFiles) {
    if (-not (Test-Path (Join-Path $BinDir $f))) { $NeedAdb = $true }
}
if ($NeedAdb) {
    Write-Host '未检测到完整 ADB 组件，正在从 Google 官方下载最新 platform-tools...' -ForegroundColor Cyan
    $ptZip = Join-Path $env:TEMP 'platform-tools-latest-windows.zip'
    $ptExtract = Join-Path $env:TEMP 'platform-tools-extract'
    if (Test-Path $ptExtract) { Remove-Item $ptExtract -Recurse -Force }
    Invoke-WebRequest -Uri 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile $ptZip
    Expand-Archive -Path $ptZip -DestinationPath $ptExtract -Force
    foreach ($f in $AdbFiles) {
        Copy-Item (Join-Path $ptExtract "platform-tools\$f") (Join-Path $BinDir $f) -Force
    }
    Remove-Item $ptZip -Force
    Remove-Item $ptExtract -Recurse -Force
}

# 3. 准备隔离 Python 虚拟环境并安装 PyInstaller
$VenvDir = Join-Path $Root '.venv'
if (-not (Test-Path $VenvDir)) {
    Write-Host '创建隔离 Python 虚拟环境 .venv...' -ForegroundColor Cyan
    python -m venv $VenvDir
}

$VenvPyInstaller = Join-Path $VenvDir 'Scripts\pyinstaller.exe'
if (-not (Test-Path $VenvPyInstaller)) {
    Write-Host '安装 PyInstaller...' -ForegroundColor Cyan
    & (Join-Path $VenvDir 'Scripts\pip.exe') install --upgrade pyinstaller
}

# 4. 打包为单文件 GUI exe（同时内置 samloader.exe + adb.exe + DLL + 应用图标）
$IconFile = Join-Path $Root 'assets\app.ico'
$ExtraArgs = @()
if (Test-Path $IconFile) {
    $ExtraArgs += @('--icon', $IconFile, '--add-data', "$IconFile;assets")
}

Write-Host '开始打包单文件 SamsungU1Flasher.exe（内置 samloader + ADB + 专属图标）...' -ForegroundColor Green
& $VenvPyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name SamsungU1Flasher `
    --add-binary "$SamloaderExe;bin" `
    --add-binary "$(Join-Path $BinDir 'adb.exe');bin" `
    --add-binary "$(Join-Path $BinDir 'AdbWinApi.dll');bin" `
    --add-binary "$(Join-Path $BinDir 'AdbWinUsbApi.dll');bin" `
    @ExtraArgs `
    (Join-Path $Root 'app.py')

$OutputExe = Join-Path $Root 'dist\SamsungU1Flasher.exe'
if (Test-Path $OutputExe) {
    $sizeMB = [Math]::Round((Get-Item $OutputExe).Length / 1MB, 2)
    Write-Host "打包完成：$OutputExe ($sizeMB MB)" -ForegroundColor Green
} else {
    throw '打包失败，未生成 dist\SamsungU1Flasher.exe'
}
