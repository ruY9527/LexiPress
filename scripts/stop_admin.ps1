<#
.SYNOPSIS
    LexiPress 本地后台优雅停止器（PID 文件优先 + 端口健康校验兜底，幂等退出 0）。

.EXAMPLE
    .\scripts\stop_admin.ps1
    .\scripts\stop_admin.ps1 -Port 8089 -Force
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot '_common.ps1')
Initialize-Utf8Console

$Config = Get-LexiPressConfig
if ($Port -le 0) { $Port = [int]$Config.Port }
if ($Port -lt 1 -or $Port -gt 65535) {
    Write-Host "✗ 端口不合法：$Port" -ForegroundColor Red
    exit 2
}

function Stop-LexiPressProcess {
    param(
        [Parameter(Mandatory = $true)][int]$TargetPid,
        [Parameter(Mandatory = $true)][string]$Reason
    )

    $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }

    $processName = $proc.ProcessName
    if ($processName -notmatch '^(python|pythonw|conda)$') {
        Write-Host ("⚠ {0} 命中 PID {1}，但进程名为 {2}，为避免误杀已跳过。" -f $Reason, $TargetPid, $processName) -ForegroundColor Yellow
        return $false
    }

    Write-Host ("▸ {0}：停止进程 {1} ({2}, PID={3})" -f $Reason, $TargetPid, $processName, $TargetPid) -ForegroundColor Cyan
    try {
        if (-not $Force) {
            $null = $proc.CloseMainWindow()
            $closed = $proc.WaitForExit(3000)
            if ($closed) { return $true }
        }
        Stop-Process -Id $TargetPid -Force -ErrorAction Stop
    }
    catch {
        Write-Host ("  ⚠ 停止失败：{0}" -f $_.Exception.Message) -ForegroundColor Yellow
        return $false
    }

    for ($i = 0; $i -lt 20; $i++) {
        if (-not (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return $true
}

$stoppedAny = $false

# -------------------------------------------------------------- 1) PID 文件优先
$recordedPid = Read-AdminPid
if ($recordedPid -gt 0) {
    if (Stop-LexiPressProcess -TargetPid $recordedPid -Reason '根据 logs/admin.pid') {
        $stoppedAny = $true
    }
    Clear-AdminPid
}

# ------------------------------------- 2) PID 失效时按端口 + 健康探活精准兜底
if (-not $stoppedAny -and (Test-AdminHealth -HostName $Config.Host -Port $Port -TimeoutSec 2)) {
    $owners = @(Get-PortOwnerPid -Port $Port)
    foreach ($owner in $owners) {
        if (Stop-LexiPressProcess -TargetPid ([int]$owner.Pid) -Reason ("端口 {0} 健康探活命中" -f $Port)) {
            $stoppedAny = $true
        }
    }
    Clear-AdminPid
}

# -------------------------------------------------------------- 3) 端口释放确认
$remaining = @()
for ($i = 0; $i -lt 20; $i++) {
    $remaining = @(Get-PortOwnerPid -Port $Port)
    if ($remaining.Count -eq 0) { break }
    Start-Sleep -Milliseconds 300
}

if ($remaining.Count -gt 0) {
    Write-Host ("⚠ 端口 {0} 仍被占用：" -f $Port) -ForegroundColor Yellow
    foreach ($owner in $remaining) {
        Write-Host ("  {0} (PID={1})" -f $owner.ProcessName, $owner.Pid) -ForegroundColor Yellow
    }
    exit 1
}

if ($stoppedAny) {
    Write-Host ("✓ LexiPress 后台已停止（端口 {0} 已释放）" -f $Port) -ForegroundColor Green
}
else {
    Write-Host ("✓ LexiPress 后台未运行，无需停止（端口 {0} 空闲）" -f $Port) -ForegroundColor Green
}
exit 0
