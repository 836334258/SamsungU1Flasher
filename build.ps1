# -*- coding: utf-8 -*-
# 一键打包脚本：将 app.py、core.py 与 bin\samloader.exe 打包为单个 Windows 可执行文件

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$BinDir = Join-Path $Root 'bin'
$SamloaderExe = Join-Path $BinDir 'samloader.exe'

if (-not (Test-Path $SamloaderExe)) {
    Write-Host '未检测到 bin\samloader.exe，正在从 topjohnwu/samloader-rs Releases 下载最新 Windows x64 版本...' -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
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

Write-Host '开始打包单文件 SamsungU1Flasher.exe（内置 samloader.exe）...' -ForegroundColor Green
& $VenvPyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name SamsungU1Flasher `
    --add-binary "$SamloaderExe;bin" `
    (Join-Path $Root 'app.py')

$OutputExe = Join-Path $Root 'dist\SamsungU1Flasher.exe'
if (Test-Path $OutputExe) {
    $sizeMB = [Math]::Round((Get-Item $OutputExe).Length / 1MB, 2)
    Write-Host "打包完成：$OutputExe ($sizeMB MB)" -ForegroundColor Green
} else {
    throw '打包失败，未生成 dist\SamsungU1Flasher.exe'
}
