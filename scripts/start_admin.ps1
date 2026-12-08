<#
.SYNOPSIS
    LexiPress 本地后台智能启动器（端口自检 / 自动构建 / 前后台双模 / 自动开浏览器）。

.EXAMPLE
    .\scripts\start_admin.ps1
    .\scripts\start_admin.ps1 -Background -OpenSite
    .\scripts\start_admin.ps1 -Port 8089 -NoBrowser
#>
[CmdletBinding()]
param(
    [string]$BindHost = '',
    [int]$Port = 0,
    [switch]$Background,
    [switch]$NoBrowser,
    [switch]$OpenSite,
    [switch]$Reload,
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot '_common.ps1')
Initialize-Utf8Console

$Root = Get-LexiPressRoot
$Config = Get-LexiPressConfig
$pythonPath = Resolve-LexiPressPython -Explicit $Python

if (-not $BindHost) { $BindHost = [string]$Config.Host }
if ($Port -le 0) { $Port = [int]$Config.Port }
if ($Port -lt 1 -or $Port -gt 65535) {
    Write-Host "✗ 端口不合法：$Port（应为 1-65535）" -ForegroundColor Red
    exit 2
}

$baseUrl = [string]$Config.BaseUrl
$probeHost = $BindHost
if ($probeHost -in @('0.0.0.0', '::', '[::]', '*')) { $probeHost = '127.0.0.1' }

$adminUrl = 'http://{0}:{1}/' -f $probeHost, $Port
$siteUrl = 'http://{0}:{1}{2}/' -f $probeHost, $Port, $baseUrl
$targetUrl = if ($OpenSite) { $siteUrl } else { $adminUrl }

$cliArgs = @('main.py', '--admin', '--host', $BindHost, '--port', [string]$Port)
# --reload 是开发热重载，仅在前台模式透传；后台托管模式保持单进程便于 PID 管理。
if ($Reload -and -not $Background) { $cliArgs += '--reload' }

# ---------------------------------------------------------------- 首次构建兜底
$distIndex = Join-Path $Root 'dist\index.html'
if (-not (Test-Path -LiteralPath $distIndex -PathType Leaf)) {
    Write-Host '▸ 未发现 dist/index.html，先执行首次静态站构建 ...' -ForegroundColor Yellow
    Push-Location -LiteralPath $Root
    try {
        & $pythonPath 'main.py' '--build-only'
        $buildCode = $LASTEXITCODE
    }
    catch {
        Write-Host ("✗ 首次构建异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
        $buildCode = 1
    }
    finally {
        Pop-Location
    }
    if ($buildCode -ne 0) {
        Write-Host "✗ 首次构建失败，后台未启动。请先运行 setup_env.ps1。" -ForegroundColor Red
        exit 1
    }
}

# ---------------------------------------------------------- 幂等保护与端口占用
if (Test-AdminHealth -HostName $BindHost -Port $Port -TimeoutSec 2) {
    Write-Host ("✓ LexiPress 后台已在运行 ({0})" -f $adminUrl) -ForegroundColor Green
    Write-Host ("  阅读站预览：{0}" -f $siteUrl) -ForegroundColor Gray
    if (-not $NoBrowser) {
        Start-Process -FilePath $targetUrl -ErrorAction SilentlyContinue
        Write-Host '  已打开浏览器。' -ForegroundColor Gray
    }
    exit 0
}

$owners = @(Get-PortOwnerPid -Port $Port)
if ($owners.Count -gt 0) {
    Write-Host ("✗ 端口 {0} 已被其他程序占用，未启动 LexiPress。" -f $Port) -ForegroundColor Red
    foreach ($owner in $owners) {
        Write-Host ("  进程：{0} · PID：{1}" -f $owner.ProcessName, $owner.Pid) -ForegroundColor Red
    }
    Write-Host ("  请换一个端口重试：.\scripts\start_admin.ps1 -Port {0}" -f ($Port + 1)) -ForegroundColor Yellow
    exit 1
}

$logDir = Join-Path $Root 'logs'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}
$outLog = Join-Path $logDir 'admin.out.log'
$errLog = Join-Path $logDir 'admin.err.log'

# ------------------------------------------------------------------ 后台托管
if ($Background) {
    Clear-AdminPid
    Write-Host ("▸ 后台启动 LexiPress Admin：{0}" -f $adminUrl) -ForegroundColor Cyan

    try {
        $proc = Start-LexiPressBackgroundProcess -FilePath $pythonPath -Arguments $cliArgs `
            -WorkingDirectory $Root -StandardOutputPath $outLog -StandardErrorPath $errLog
    }
    catch {
        Write-Host ("✗ 后台进程启动失败：{0}" -f $_.Exception.Message) -ForegroundColor Red
        exit 1
    }

    Write-AdminPid -ProcessId ([int]$proc.Id)

    $ready = $false
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $proc.Refresh()
        if ($proc.HasExited) {
            Write-Host ("✗ 后台进程提前退出（exit={0}）" -f $proc.ExitCode) -ForegroundColor Red
            if (Test-Path -LiteralPath $errLog -PathType Leaf) {
                Write-Host '  错误日志尾部：' -ForegroundColor Red
                Get-Content -LiteralPath $errLog -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object {
                    Write-Host ("    {0}" -f $_) -ForegroundColor Red
                }
            }
            Clear-AdminPid
            exit 1
        }
        if (Test-AdminHealth -HostName $BindHost -Port $Port -TimeoutSec 1) {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 400
    }

    if (-not $ready) {
        Write-Host "✗ 等待后台就绪超时（15s），请检查 logs/admin.err.log。" -ForegroundColor Red
        exit 1
    }

    Write-Host ''
    Write-Host '✓ LexiPress 后台已就绪' -ForegroundColor Green
    Write-Host ("  后台地址  ：{0}" -f $adminUrl)
    Write-Host ("  阅读站预览：{0}" -f $siteUrl)
    Write-Host ("  PID       ：{0}" -f $proc.Id)
    Write-Host ("  运行日志  ：logs\admin.out.log / logs/admin.err.log")
    Write-Host '  停止命令  ：.\stop.bat 或 .\scripts\stop_admin.ps1'
    if (-not $NoBrowser) {
        Start-Process -FilePath $targetUrl -ErrorAction SilentlyContinue
        Write-Host '  已打开浏览器。' -ForegroundColor Gray
    }
    exit 0
}

# ------------------------------------------------------------------ 前台交互
$browserJob = $null
if (-not $NoBrowser) {
    $browserJob = Start-Job -Name 'LexiPressBrowserWaiter' -ScriptBlock {
        param(
            [string]$ProbeHost,
            [int]$ProbePort,
            [string]$Url
        )
        $deadline = (Get-Date).AddSeconds(25)
        while ((Get-Date) -lt $deadline) {
            try {
                $uri = 'http://{0}:{1}/api/dashboard' -f $ProbeHost, $ProbePort
                $response = Invoke-WebRequest -Uri $uri -UseBasicParsing -TimeoutSec 1 -ErrorAction Stop
                if ([int]$response.StatusCode -eq 200) {
                    Start-Process -FilePath $Url -ErrorAction SilentlyContinue
                    return
                }
            }
            catch {
                # 服务尚未就绪，继续轮询。
            }
            Start-Sleep -Milliseconds 400
        }
    } -ArgumentList $probeHost, $Port, $targetUrl
}

Write-Host ("▸ 前台启动 LexiPress Admin：{0}" -f $adminUrl) -ForegroundColor Cyan
Write-Host '  按 Ctrl+C 可干净退出。' -ForegroundColor Gray

$exitCode = 1
Push-Location -LiteralPath $Root
try {
    & $pythonPath @cliArgs
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Host ("✗ 前台运行异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
    $exitCode = 1
}
finally {
    Pop-Location
    if ($browserJob) {
        Stop-Job -Job $browserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
}

exit $exitCode
