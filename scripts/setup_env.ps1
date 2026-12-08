<#
.SYNOPSIS
    LexiPress 首次环境一键自检与初始化（复用 conda base，不新建虚拟环境）。

.EXAMPLE
    .\scripts\setup_env.ps1
    .\scripts\setup_env.ps1 -AutoInstall
#>
[CmdletBinding()]
param(
    [switch]$AutoInstall
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot '_common.ps1')
Initialize-Utf8Console

$Root = Get-LexiPressRoot
$pythonPath = Resolve-LexiPressPython

Write-Host ''
Write-Host '====================================================' -ForegroundColor Green
Write-Host '  LexiPress · 环境自检与初始化' -ForegroundColor Green
Write-Host '====================================================' -ForegroundColor Green

# ------------------------------------------------------------------ 1) Python
Write-Host "`n[1/5] 定位 conda base Python" -ForegroundColor Cyan
Write-Host ("  Python: {0}" -f $pythonPath)

$versionText = ''
try {
    $versionText = [string](& $pythonPath '--version' 2>&1)
}
catch {
    Write-Host ("✗ 无法执行 Python：{0}" -f $_.Exception.Message) -ForegroundColor Red
    exit 1
}

$major = 0
$minor = 0
if ($versionText -match '(\d+)\.(\d+)') {
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
}
Write-Host ("  版本  ：{0}" -f $versionText)
if (($major -lt 3) -or ($major -eq 3 -and $minor -lt 11)) {
    Write-Host '✗ LexiPress 要求 Python 3.11+，当前版本过低。' -ForegroundColor Red
    exit 1
}

# ------------------------------------------------------------------ 2) 依赖
Write-Host "`n[2/5] 检查核心依赖" -ForegroundColor Cyan
$probeModules = 'import fastapi, uvicorn, yaml, jinja2, pydantic, dotenv, pytest, httpx, feedparser, trafilatura'
$probeOutput = @(& $pythonPath -c $probeModules 2>&1)
$probeCode = $LASTEXITCODE
if ($null -eq $probeCode) { $probeCode = 1 }

if ($probeCode -eq 0) {
    Write-Host '  ✓ 核心依赖齐全' -ForegroundColor Green
}
else {
    Write-Host '  ⚠ 检测到缺失依赖：' -ForegroundColor Yellow
    $probeOutput | Select-Object -First 5 | ForEach-Object { Write-Host ("    {0}" -f $_) -ForegroundColor Yellow }
    $install = [bool]$AutoInstall
    if (-not $install) {
        try {
            $answer = Read-Host '  是否使用当前 conda base 环境补装依赖？输入 y 确认，直接回车跳过 [y/N]'
            $install = ($answer.Trim().ToLowerInvariant() -eq 'y')
        }
        catch {
            $install = $false
        }
    }

    if ($install) {
        Write-Host '  ▸ 正在执行 python -m pip install -r requirements.txt ...' -ForegroundColor Cyan
        Push-Location -LiteralPath $Root
        try {
            & $pythonPath -m pip install -r requirements.txt
            $pipCode = $LASTEXITCODE
        }
        catch {
            Write-Host ("  ✗ 安装异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
            $pipCode = 1
        }
        finally {
            Pop-Location
        }
        if ($null -eq $pipCode) { $pipCode = 1 }
        if ($pipCode -ne 0) {
            Write-Host '  ✗ 依赖安装失败，请手动运行上方 pip 命令后重试。' -ForegroundColor Red
            exit 1
        }
        Write-Host '  ✓ 依赖安装完成' -ForegroundColor Green
    }
    else {
        Write-Host '  已跳过安装。完整功能可能不可用，可稍后运行：.\scripts\setup_env.ps1 -AutoInstall' -ForegroundColor Yellow
    }
}

# ------------------------------------------------------------------ 3) .env
Write-Host "`n[3/5] 检查 .env 配置" -ForegroundColor Cyan
$envFile = Join-Path $Root '.env'
$envExample = Join-Path $Root '.env.example'
if (Test-Path -LiteralPath $envFile -PathType Leaf) {
    Write-Host '  ✓ .env 已存在' -ForegroundColor Green
}
elseif (Test-Path -LiteralPath $envExample -PathType Leaf) {
    Copy-Item -LiteralPath $envExample -Destination $envFile
    Write-Host '  ✓ 已从 .env.example 创建 .env' -ForegroundColor Green
    Write-Host '  提示：填入 LLM_API_KEY 可解锁完整翻译与生词；不填也可规则模式运行。' -ForegroundColor Yellow
}
else {
    Write-Host '  ⚠ 未找到 .env.example，跳过 .env 初始化。' -ForegroundColor Yellow
}

# ------------------------------------------------------------------ 4) 首建
Write-Host "`n[4/5] 检查 dist 静态站" -ForegroundColor Cyan
$distIndex = Join-Path $Root 'dist\index.html'
if (Test-Path -LiteralPath $distIndex -PathType Leaf) {
    Write-Host '  ✓ dist/index.html 已存在' -ForegroundColor Green
}
else {
    Write-Host '  ▸ 首次构建静态站 ...' -ForegroundColor Cyan
    Push-Location -LiteralPath $Root
    try {
        & $pythonPath 'main.py' '--build-only'
        $buildCode = $LASTEXITCODE
    }
    catch {
        Write-Host ("  ✗ 构建异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
        $buildCode = 1
    }
    finally {
        Pop-Location
    }
    if ($null -eq $buildCode) { $buildCode = 1 }
    if ($buildCode -ne 0) {
        Write-Host '  ✗ 静态站构建失败。' -ForegroundColor Red
        exit 1
    }
    Write-Host '  ✓ 静态站构建完成' -ForegroundColor Green
}

# ------------------------------------------------------------------ 5) 体检
Write-Host "`n[5/5] 运行上线体检 (--doctor)" -ForegroundColor Cyan
Push-Location -LiteralPath $Root
try {
    & $pythonPath 'main.py' '--doctor'
    $doctorCode = $LASTEXITCODE
}
catch {
    Write-Host ("✗ 体检异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
    $doctorCode = 1
}
finally {
    Pop-Location
}
if ($null -eq $doctorCode) { $doctorCode = 1 }

if ($doctorCode -eq 0) {
    Write-Host "`n✓ LexiPress 环境就绪：双击 start.bat 或 lexipress.bat 即可使用。" -ForegroundColor Green
}
else {
    Write-Host "`n✗ 体检未通过，请根据上方报告处理后重试。" -ForegroundColor Red
}
exit $doctorCode
