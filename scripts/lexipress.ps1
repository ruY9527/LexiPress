<#
.SYNOPSIS
    LexiPress 统一运维总控台：子命令直跑，无参数进入中文编号菜单。

.EXAMPLE
    .\scripts\lexipress.ps1 status
    .\scripts\lexipress.ps1 help
    .\scripts\lexipress.ps1 doctor --check-feeds
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$Command = '',
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest = @()
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot '_common.ps1')
Initialize-Utf8Console

$Root = Get-LexiPressRoot
$Config = Get-LexiPressConfig
$pythonPath = Resolve-LexiPressPython
$script:LastCommandExit = 0

function Write-Section {
    param([string]$Title)
    Write-Host ''
    Write-Host ('─' * 60) -ForegroundColor DarkGray
    Write-Host ("  {0}" -f $Title) -ForegroundColor Cyan
    Write-Host ('─' * 60) -ForegroundColor DarkGray
}

function Invoke-ChildScript {
    param(
        [Parameter(Mandatory = $true)][string]$ScriptName,
        [string[]]$ScriptArgs = @()
    )

    $fullPath = Join-Path $PSScriptRoot $ScriptName
    $exe = Get-Command powershell.exe -CommandType Application -ErrorAction SilentlyContinue
    $exePath = if ($exe) { $exe.Source } else { 'powershell.exe' }
    & $exePath -NoProfile -ExecutionPolicy Bypass -File $fullPath @ScriptArgs
    $code = $LASTEXITCODE
    if ($null -eq $code) { $code = 0 }
    return [int]$code
}

function Invoke-PythonCommand {
    param([string[]]$PythonArgs = @())

    Push-Location -LiteralPath $Root
    try {
        & $pythonPath @PythonArgs
        $code = $LASTEXITCODE
    }
    catch {
        Write-Host ("✗ 执行异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
        $code = 1
    }
    finally {
        Pop-Location
    }
    if ($null -eq $code) { $code = 0 }
    return [int]$code
}

function Show-LexiPressHelp {
    Write-Host ''
    Write-Host '====================================================' -ForegroundColor Green
    Write-Host '  LexiPress · 外刊精读工坊 控制台' -ForegroundColor Green
    Write-Host '====================================================' -ForegroundColor Green
    Write-Host '  用法：lexipress.bat <子命令> [参数]'
    Write-Host ''
    Write-Host '  admin     启动本地后台并打开浏览器（后台运行）'
    Write-Host '  site      启动后台并直接打开阅读站预览 (/LexiPress/)'
    Write-Host '  stop      停止本地后台'
    Write-Host '  status    查看后台运行 / PID / 端口 / dist / 篇数 / 定时任务'
    Write-Host '  crawl     仅采集外刊入库 (--crawl-only)'
    Write-Host '  full      全自动流水线 (--pipeline full)'
    Write-Host '  build     仅重建静态站 (--build-only)'
    Write-Host '  doctor    系统上线体检 (--doctor，可透传 --check-feeds / --ping-llm)'
    Write-Host '  setup     首次环境自检与初始化'
    Write-Host '  test      运行 pytest + 全部 Node 前端测试'
    Write-Host '  help      显示本帮助'
    Write-Host ''
    Write-Host '  双击 lexipress.bat 且不带参数时，会进入编号中文交互菜单。'
    Write-Host '====================================================' -ForegroundColor Green
}

function Show-LexiPressStatus {
    Write-Section 'LexiPress 运行状态'

    $port = [int]$Config.Port
    $running = Test-AdminHealth -HostName ([string]$Config.Host) -Port $port -TimeoutSec 2
    $recordedPid = Read-AdminPid
    $processName = '-'
    if ($recordedPid -gt 0) {
        $proc = Get-Process -Id $recordedPid -ErrorAction SilentlyContinue
        if ($proc) { $processName = $proc.ProcessName }
    }

    Write-Host ("  后台状态  ：{0}" -f $(if ($running) { '运行中' } else { '未运行' }))
    Write-Host ("  绑定地址  ：http://{0}:{1}/" -f $Config.Host, $port)
    Write-Host ("  PID       ：{0} ({1})" -f $(if ($recordedPid -gt 0) { $recordedPid } else { '-' }), $processName)

    $owners = @(Get-PortOwnerPid -Port $port)
    if ($owners.Count -eq 0) {
        Write-Host ("  端口 {0}    ：空闲" -f $port)
    }
    else {
        foreach ($owner in $owners) {
            Write-Host ("  端口 {0}    ：{1} (PID={2})" -f $port, $owner.ProcessName, $owner.Pid)
        }
    }

    $distIndex = Join-Path $Root 'dist\index.html'
    if (Test-Path -LiteralPath $distIndex -PathType Leaf) {
        $builtAt = (Get-Item -LiteralPath $distIndex).LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
        Write-Host ("  dist 构建 ：{0}" -f $builtAt)
    }
    else {
        Write-Host '  dist 构建 ：尚未构建（可运行 build）' -ForegroundColor Yellow
    }

    $indexFile = Join-Path $Root 'data\index.json'
    $articleCount = 0
    if (Test-Path -LiteralPath $indexFile -PathType Leaf) {
        try {
            $index = Get-Content -LiteralPath $indexFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($index -and $index.PSObject.Properties['count']) {
                $articleCount = [int]$index.count
            }
            elseif ($index -and $index.PSObject.Properties['articles']) {
                $articleCount = @($index.articles).Count
            }
        }
        catch {
            $articleCount = 0
        }
    }
    Write-Host ("  已发布篇数：{0}" -f $articleCount)

    $taskState = '未注册'
    try {
        $task = Get-ScheduledTask -TaskName 'LexiPress-Daily' -ErrorAction Stop
        $taskState = [string]$task.State
    }
    catch {
        # 任务不存在或当前账户无权限查询时，不做额外外部调用，保持状态一屏可见即可。
        $taskState = '未注册/不可查询'
    }
    Write-Host ("  定时任务  ：LexiPress-Daily · {0}" -f $taskState)
    Write-Host ''
}

function Invoke-LexiPressCommand {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [string[]]$CommandArgs = @()
    )

    $script:LastCommandExit = 0
    switch ($Name.ToLowerInvariant()) {
        'admin' {
            $script:LastCommandExit = Invoke-ChildScript -ScriptName 'start_admin.ps1' -ScriptArgs (@('-Background') + $CommandArgs)
        }
        'site' {
            $script:LastCommandExit = Invoke-ChildScript -ScriptName 'start_admin.ps1' -ScriptArgs (@('-Background', '-OpenSite') + $CommandArgs)
        }
        'stop' {
            $script:LastCommandExit = Invoke-ChildScript -ScriptName 'stop_admin.ps1' -ScriptArgs $CommandArgs
        }
        'status' {
            Show-LexiPressStatus
        }
        'crawl' {
            $script:LastCommandExit = Invoke-PythonCommand -PythonArgs (@('main.py', '--crawl-only') + $CommandArgs)
        }
        'full' {
            $script:LastCommandExit = Invoke-PythonCommand -PythonArgs (@('main.py', '--pipeline', 'full') + $CommandArgs)
        }
        'build' {
            $script:LastCommandExit = Invoke-PythonCommand -PythonArgs (@('main.py', '--build-only') + $CommandArgs)
        }
        'doctor' {
            $script:LastCommandExit = Invoke-PythonCommand -PythonArgs (@('main.py', '--doctor') + $CommandArgs)
        }
        'setup' {
            $script:LastCommandExit = Invoke-ChildScript -ScriptName 'setup_env.ps1' -ScriptArgs $CommandArgs
        }
        'test' {
            Write-Section 'pytest 全量回归'
            $script:LastCommandExit = Invoke-PythonCommand -PythonArgs @('-m', 'pytest', 'tests', '-q')
            if ($script:LastCommandExit -ne 0) { break }

            Write-Section 'Node 前端测试'
            $nodeFiles = @(Get-ChildItem -LiteralPath (Join-Path $Root 'tests') -Filter 'frontend_*.test.js' -File)
            foreach ($file in $nodeFiles) {
                Write-Host ("▸ node {0}" -f $file.Name) -ForegroundColor Cyan
                Push-Location -LiteralPath $Root
                try {
                    & node $file.FullName
                    $code = $LASTEXITCODE
                }
                catch {
                    Write-Host ("  ✗ 执行异常：{0}" -f $_.Exception.Message) -ForegroundColor Red
                    $code = 1
                }
                finally {
                    Pop-Location
                }
                if ($null -eq $code) { $code = 0 }
                if ([int]$code -ne 0) {
                    $script:LastCommandExit = [int]$code
                    break
                }
            }
        }
        'help' {
            Show-LexiPressHelp
        }
        default {
            Write-Host ("✗ 未知子命令：{0}" -f $Name) -ForegroundColor Red
            Show-LexiPressHelp
            $script:LastCommandExit = 2
        }
    }
}

if (-not $Command) {
    $menuMap = @{
        '1' = 'admin'
        '2' = 'site'
        '3' = 'crawl'
        '4' = 'full'
        '5' = 'build'
        '6' = 'doctor'
        '7' = 'status'
        '8' = 'stop'
        '9' = 'test'
        's' = 'setup'
        'h' = 'help'
    }

    while ($true) {
        Write-Host ''
        Write-Host '====================================================' -ForegroundColor Green
        Write-Host '  LexiPress · 外刊精读工坊 控制台' -ForegroundColor Green
        Write-Host '====================================================' -ForegroundColor Green
        Write-Host '  [1] 启动本地后台并打开浏览器（后台运行）'
        Write-Host '  [2] 打开前台阅读站预览（/LexiPress/）'
        Write-Host '  [3] 采集最新外刊入候选池（--crawl-only）'
        Write-Host '  [4] 全自动流水线：采集 → 精选 → 解析 → 构建'
        Write-Host '  [5] 仅重建静态站点（--build-only）'
        Write-Host '  [6] 系统上线体检（--doctor）'
        Write-Host '  [7] 查看运行状态与每日定时任务'
        Write-Host '  [8] 停止本地后台服务'
        Write-Host '  [9] 运行全量回归测试'
        Write-Host '  [S] 首次环境自检与初始化'
        Write-Host '  [H] 查看命令帮助'
        Write-Host '  [0] 退出'
        Write-Host '====================================================' -ForegroundColor Green

        $choice = Read-Host '请输入编号'
        if ($choice -eq '0') { exit 0 }

        $normalized = $choice.Trim().ToLowerInvariant()
        if ($menuMap.ContainsKey($normalized)) {
            Invoke-LexiPressCommand -Name $menuMap[$normalized] -CommandArgs @()
        }
        else {
            Write-Host '✗ 无效编号，请重新输入。' -ForegroundColor Red
        }

        $null = Read-Host '按回车返回菜单'
    }
}

Invoke-LexiPressCommand -Name $Command -CommandArgs $Rest
exit $script:LastCommandExit
