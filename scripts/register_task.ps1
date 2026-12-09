<#
.SYNOPSIS
    LexiPress Windows 计划任务管理器（LocalSchedulerKit · v2.2）

.DESCRIPTION
    注册 / 查看 / 卸载 Windows 计划任务 `LexiPress-Daily`，让它每天定时调用
    scripts/run_daily.ps1 完成采集 + 精读 + 构建。

.PARAMETER Action
    install    创建或覆盖 LexiPress-Daily 计划任务
    status     查看任务状态、下次触发时刻与最近一次运行结果
    uninstall  删除该计划任务

.PARAMETER Time
    每日触发时刻，24 小时制 "HH:mm"，默认 07:30

.PARAMETER Mode
    crawl | full | autopublish，决定 run_daily.ps1 的执行深度，默认 crawl（更省 LLM 成本）

.PARAMETER Limit
    crawl/full 模式每日发布上限，0 表示使用 settings.yaml 里的 daily_publish_limit

.PARAMETER Top
    autopublish 模式精选篇数（传给 run_daily.ps1 -Top，默认由 CLI 取 5）

.PARAMETER AutoPush
    注册时附带 -AutoPush，让每日任务跑完自动 commit + push

.PARAMETER TaskName
    计划任务名称，默认 LexiPress-Daily

.EXAMPLE
    .\scripts\register_task.ps1 -Action install -Time "07:30" -Mode crawl
    .\scripts\register_task.ps1 -Action install -Time "07:30" -Mode autopublish -Top 5 -AutoPush
    .\scripts\register_task.ps1 -Action status
    .\scripts\register_task.ps1 -Action uninstall
#>
[CmdletBinding()]
param(
    [ValidateSet('install', 'status', 'uninstall')]
    [string]$Action = 'status',

    [ValidatePattern('^\d{1,2}:\d{2}$')]
    [string]$Time = '07:30',

    [ValidateSet('crawl', 'full', 'autopublish')]
    [string]$Mode = 'crawl',

    [int]$Limit = 0,

    [int]$Top = 0,

    [switch]$AutoPush,

    [string]$TaskName = 'LexiPress-Daily'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
$Runner = Join-Path $ScriptDir 'run_daily.ps1'

function Write-Info {
    param([string]$Message, [string]$Color = 'Gray')
    Write-Host $Message -ForegroundColor $Color
}

function Assert-Runner {
    if (-not (Test-Path -LiteralPath $Runner)) {
        throw "找不到 run_daily.ps1：$Runner"
    }
}

function ConvertTo-StartTime {
    param([string]$Text)
    $parts = $Text.Split(':')
    $hour = [int]$parts[0]
    $minute = [int]$parts[1]
    if ($hour -lt 0 -or $hour -gt 23 -or $minute -lt 0 -or $minute -gt 59) {
        throw "时间格式非法：$Text（应为 00:00 - 23:59）"
    }
    return (Get-Date -Hour $hour -Minute $minute -Second 0)
}

function Get-TaskRecord {
    param([string]$Name)
    try {
        return Get-ScheduledTask -TaskName $Name -ErrorAction Stop
    }
    catch {
        return $null
    }
}

switch ($Action) {
    'install' {
        Assert-Runner

        $pwshPath = (Get-Command pwsh -ErrorAction SilentlyContinue)
        if (-not $pwshPath) { $pwshPath = Get-Command powershell -ErrorAction SilentlyContinue }
        if (-not $pwshPath) { throw '未找到 PowerShell 可执行文件（pwsh / powershell）' }

        $argumentParts = @(
            '-NoProfile'
            '-ExecutionPolicy', 'Bypass'
            '-File', ('"{0}"' -f $Runner)
            '-Mode', $Mode
        )
        if ($Mode -eq 'autopublish') {
            if ($Top -gt 0) { $argumentParts += @('-Top', "$Top") }
        }
        elseif ($Limit -gt 0) { $argumentParts += @('-Limit', "$Limit") }
        if ($AutoPush) { $argumentParts += '-AutoPush' }
        $argumentLine = ($argumentParts -join ' ')

        $startAt = ConvertTo-StartTime -Text $Time

        $action = New-ScheduledTaskAction -Execute $pwshPath.Source -Argument $argumentLine -WorkingDirectory $Root
        $trigger = New-ScheduledTaskTrigger -Daily -At $startAt
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -StartWhenAvailable `
            -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
            -MultipleInstances IgnoreNew

        $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited

        $existing = Get-TaskRecord -Name $TaskName
        if ($existing) {
            Write-Info ("检测到已存在的任务 {0}，先移除后重建" -f $TaskName) 'Yellow'
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        }

        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $action `
            -Trigger $trigger `
            -Settings $settings `
            -Principal $principal `
            -Description 'LexiPress 每日自动采集 / 精选 / 精读 / 媒体本地化 / 构建（v2.6 LocalSchedulerKit）' | Out-Null

        Write-Info ("✓ 已注册计划任务 {0}" -f $TaskName) 'Green'
        Write-Info ("  触发时间 : 每日 {0}" -f $Time)
        Write-Info ("  执行模式 : {0}{1}{2}" -f $Mode, $(if ($Mode -eq 'autopublish' -and $Top -gt 0) { " -Top $Top" } else { '' }), $(if ($AutoPush) { '（含 AutoPush）' } else { '' }))
        Write-Info ("  工作目录 : {0}" -f $Root)
        Write-Info ("  可执行   : {0} {1}" -f $pwshPath.Source, $argumentLine)
        Write-Info ''
        Write-Info '可用以下命令立即试跑：' 'Gray'
        Write-Info ("  Start-ScheduledTask -TaskName {0}" -f $TaskName) 'DarkGray'
    }

    'status' {
        $task = Get-TaskRecord -Name $TaskName
        if (-not $task) {
            Write-Info ("✗ 计划任务 {0} 尚未注册" -f $TaskName) 'Yellow'
            Write-Info ("  安装：.\scripts\register_task.ps1 -Action install -Time ""07:30"" -Mode crawl") 'DarkGray'
            break
        }

        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Info ("✓ 计划任务 {0}" -f $TaskName) 'Green'
        Write-Info ("  状态     : {0}" -f $task.State)
        Write-Info ("  下次运行 : {0}" -f $(if ($info.NextRunTime) { $info.NextRunTime } else { '（无）' }))
        Write-Info ("  上次运行 : {0}" -f $(if ($info.LastRunTime -and $info.LastRunTime.Year -gt 1900) { $info.LastRunTime } else { '（尚未运行）' }))
        Write-Info ("  上次结果 : 0x{0:X}" -f $info.LastTaskResult)
        if ($info.LastTaskResult -ne 0) {
            Write-Info '  提示：非 0 结果请查 logs/daily-*.log 定位原因' 'Yellow'
        }

        $action = $task.Actions | Select-Object -First 1
        if ($action) {
            Write-Info ("  可执行   : {0}" -f $action.Execute)
            Write-Info ("  参数     : {0}" -f $action.Arguments)
            if ($action.WorkingDirectory) { Write-Info ("  工作目录 : {0}" -f $action.WorkingDirectory) }
        }
        $trigger = $task.Triggers | Select-Object -First 1
        if ($trigger -and $trigger.StartBoundary) {
            Write-Info ("  触发     : {0}" -f $trigger.StartBoundary)
        }

        # 最近一次日志的尾部，便于快速判断成败
        $logDir = Join-Path $Root 'logs'
        if (Test-Path -LiteralPath $logDir) {
            $latest = Get-ChildItem -LiteralPath $logDir -Filter 'daily-*.log' -File -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -First 1
            if ($latest) {
                Write-Info ''
                Write-Info ("  最近日志 : {0}" -f $latest.FullName) 'Gray'
                Get-Content -LiteralPath $latest.FullName -Tail 8 | ForEach-Object { Write-Info ("    " + $_) 'DarkGray' }
            }
        }
    }

    'uninstall' {
        $task = Get-TaskRecord -Name $TaskName
        if (-not $task) {
            Write-Info ("计划任务 {0} 不存在，无需卸载" -f $TaskName) 'Yellow'
            break
        }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Info ("✓ 已卸载计划任务 {0}" -f $TaskName) 'Green'
    }
}
