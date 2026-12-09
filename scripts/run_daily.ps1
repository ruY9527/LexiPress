<#
.SYNOPSIS
    LexiPress 每日自动流水线运行器（LocalSchedulerKit · v2.2）

.DESCRIPTION
    自动定位 conda base 环境的 python，执行爬取 / 全量流水线，输出按天归档的日志，
    并清理 30 天前的旧日志。可被 Windows 计划任务（LexiPress-Daily）直接调用。

.PARAMETER Mode
    crawl       仅采集 + 打分（不调用 LLM，最省成本）
    full        采集 → 主编排序 → 逐篇精读解析 → 构建静态站点（默认）
    autopublish v2.6 无头闭环：采集 → 多样性精选 → 解析 → 本地化 → 门禁 → 构建

.PARAMETER Limit
    full 模式每日发布上限（传给 --limit），留空则使用 config/settings.yaml 的 daily_publish_limit

.PARAMETER Top
    autopublish 模式精选篇数（传给 --top，默认由 CLI 取 5）

.PARAMETER SkipCrawl
    autopublish 模式跳过抓取，直接从候选池精选

.PARAMETER DryRun
    autopublish 模式只打印精选榜单，不落盘、不构建、不推送

.PARAMETER AutoPush
    构建完成后自动 git commit + push（需仓库已配置远端与凭据）

.PARAMETER Python
    显式指定 python 可执行文件路径（默认自动探测 conda base）

.PARAMETER RetainDays
    日志保留天数（默认 30）

.EXAMPLE
    .\scripts\run_daily.ps1 -Mode crawl -Limit 3
    .\scripts\run_daily.ps1 -Mode full -AutoPush
    .\scripts\run_daily.ps1 -Mode autopublish -Top 5 -AutoPush
    .\scripts\run_daily.ps1 -Mode autopublish -Top 5 -SkipCrawl -DryRun
#>
[CmdletBinding()]
param(
    [ValidateSet('crawl', 'full', 'autopublish')]
    [string]$Mode = 'full',

    [int]$Limit = 0,

    [int]$Top = 0,

    [switch]$SkipCrawl,

    [switch]$DryRun,

    [switch]$AutoPush,

    [string]$Python = '',

    [int]$RetainDays = 30
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# ---------------------------------------------------------------- 路径与工具函数
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
# 公共函数库：Python 探测 / UTF-8 控制台 / 端口与 PID 工具统一复用
. (Join-Path $ScriptDir '_common.ps1')
# git 在 Windows 管理员/所有者不一致时需显式声明安全目录
$gitSafe = $Root -replace '\\', '/'
$LogDir = Join-Path $Root 'logs'

if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$Stamp = Get-Date -Format 'yyyy-MM-dd'
$LogFile = Join-Path $LogDir ("daily-{0}.log" -f $Stamp)

function Write-Log {
    param(
        [Parameter(Mandatory)][string]$Message,
        [ValidateSet('INFO', 'WARN', 'ERROR', 'STEP')][string]$Level = 'INFO'
    )
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $line = "[{0}] [{1}] {2}" -f $ts, $Level, $Message
    Add-Content -LiteralPath $LogFile -Value $line -Encoding utf8
    switch ($Level) {
        'ERROR' { Write-Host $line -ForegroundColor Red }
        'WARN' { Write-Host $line -ForegroundColor Yellow }
        'STEP' { Write-Host $line -ForegroundColor Cyan }
        default { Write-Host $line }
    }
}

# ------------------------------------------------------------------ 旧日志清理
function Remove-StaleLogs {
    param([int]$Days)
    if ($Days -le 0) { return 0 }
    $cutoff = (Get-Date).Date.AddDays(-$Days)
    $removed = 0
    Get-ChildItem -LiteralPath $LogDir -Filter 'daily-*.log' -File -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.LastWriteTime -lt $cutoff) {
            try {
                Remove-Item -LiteralPath $_.FullName -Force
                $removed++
            }
            catch {
                Write-Log -Level WARN -Message ("旧日志删除失败：{0}（{1}）" -f $_.Name, $_.Exception.Message)
            }
        }
    }
    return $removed
}

# -------------------------------------------------------------------- 主流程
$startedAt = Get-Date
Write-Log -Level STEP -Message ('=' * 68)
Write-Log -Level STEP -Message ("LexiPress 每日任务启动 · Mode={0} · Limit={1} · Top={2} · SkipCrawl={3} · DryRun={4} · AutoPush={5}" -f $Mode, $Limit, $Top, [bool]$SkipCrawl, [bool]$DryRun, [bool]$AutoPush)

$pythonPath = Resolve-LexiPressPython -Explicit $Python
Write-Log -Message ("Python: {0}" -f $pythonPath)

if (-not (Test-Path -LiteralPath (Join-Path $Root 'main.py'))) {
    Write-Log -Level ERROR -Message ("工作目录异常，找不到 main.py：{0}" -f $Root)
    exit 2
}

# 确保 UTF-8 输出（Windows 控制台默认 GBK 会让中文日志花屏）
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'

$arguments = switch ($Mode) {
    'crawl' { @('main.py', '--crawl-only') }
    'autopublish' { @('main.py', '--autopublish') }
    default { @('main.py', '--pipeline', 'full') }
}
if ($Mode -eq 'autopublish') {
    if ($Top -gt 0) { $arguments += @('--top', "$Top") }
    if ($SkipCrawl) { $arguments += @('--skip-crawl') }
    if ($DryRun) { $arguments += @('--dry-run') }
}
elseif ($Limit -gt 0) { $arguments += @('--limit', "$Limit") }
$arguments += @('--trigger', 'schedule')

Write-Log -Message ("命令: {0} {1}" -f $pythonPath, ($arguments -join ' '))

$preImages = @{}
if ($AutoPush) {
    # 记录构建前的 dist 指纹，便于判断本次是否有真实变更
    $indexFile = Join-Path $Root 'data\index.json'
    if (Test-Path -LiteralPath $indexFile) {
        $preImages['index'] = (Get-FileHash -LiteralPath $indexFile -Algorithm SHA256).Hash
    }
}

$exitCode = 0
Push-Location -LiteralPath $Root
try {
    & $pythonPath @arguments 2>&1 | ForEach-Object {
        $text = [string]$_
        Add-Content -LiteralPath $LogFile -Value ("    {0}" -f $text) -Encoding utf8
        Write-Host $text
    }
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Log -Level ERROR -Message ("执行异常：{0}" -f $_.Exception.Message)
    $exitCode = 1
}
finally {
    Pop-Location
}

if ($exitCode -eq 0) {
    Write-Log -Message ("流水线执行成功（exit=0）")
}
else {
    Write-Log -Level ERROR -Message ("流水线执行失败（exit={0}），详见上方输出" -f $exitCode)
}

# ------------------------------------------------------------------ 自动推送
if ($AutoPush -and $DryRun) {
    Write-Log -Level WARN -Message 'DryRun 模式跳过 AutoPush，不提交、不推送'
}
elseif ($AutoPush -and $exitCode -eq 0) {
    Write-Log -Level STEP -Message 'AutoPush：提交并推送静态站点与数据'
    Push-Location -LiteralPath $Root
    try {
        $changed = $false
        $indexFile = Join-Path $Root 'data\index.json'
        if (Test-Path -LiteralPath $indexFile) {
            $postHash = (Get-FileHash -LiteralPath $indexFile -Algorithm SHA256).Hash
            if ($preImages.ContainsKey('index') -and $preImages['index'] -ne $postHash) { $changed = $true }
        }

        # 定时任务只允许提交内容与配置资产；其余本地改动一律不碰、不推。
        $allowList = @('data/index.json', 'data/parsed/', 'data/media/', 'config/feeds.yaml', 'config/settings.yaml')
        $stageTargets = @()
        foreach ($rel in $allowList) {
            $fullPath = Join-Path $Root $rel.Replace('/', [IO.Path]::DirectorySeparatorChar)
            if (Test-Path -LiteralPath $fullPath) { $stageTargets += $rel }
        }
        if ($stageTargets.Count -eq 0) {
            Write-Log -Level WARN -Message 'AutoPush 白名单路径均不存在，跳过 commit / push'
        }
        else {
            & git -c "safe.directory=$gitSafe" add -- @stageTargets 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Log -Level WARN -Message 'git add 白名单暂存失败，跳过 commit / push'
            }
            else {
                $staged = @(& git -c "safe.directory=$gitSafe" diff --cached --name-only 2>&1)
                if ($LASTEXITCODE -ne 0) {
                    Write-Log -Level WARN -Message '无法读取暂存区清单，跳过 commit / push'
                }
                else {
                    $unexpected = @($staged | Where-Object {
                        $path = [string]$_
                        $path -and $path -ne 'data/index.json' -and $path -ne 'config/feeds.yaml' -and `
                            $path -ne 'config/settings.yaml' -and -not $path.StartsWith('data/parsed/') -and `
                            -not $path.StartsWith('data/media/')
                    })
                    if ($unexpected.Count -gt 0) {
                        Write-Log -Level WARN -Message ("暂存区含白名单外文件，已中止自动推送：{0}" -f ($unexpected -join ', '))
                    }
                    else {
                        & git -c "safe.directory=$gitSafe" diff --cached --quiet 2>&1 | Out-Null
                        if ($LASTEXITCODE -eq 0) {
                            Write-Log -Message 'AutoPush 白名单内无真实变更，跳过 commit / push'
                        }
                        elseif ($LASTEXITCODE -ne 1) {
                            Write-Log -Level WARN -Message '无法判断暂存区是否有变更，跳过 commit / push'
                        }
                        else {
                            $msg = ("chore(daily): 自动更新 {0} 期精读内容" -f $Stamp)
                            & git -c "safe.directory=$gitSafe" commit -m $msg 2>&1 | ForEach-Object { Write-Log -Message ("    " + [string]$_) }
                            if ($LASTEXITCODE -ne 0) {
                                Write-Log -Level WARN -Message 'git commit 失败，已跳过 git push'
                            }
                            else {
                                & git -c "safe.directory=$gitSafe" push 2>&1 | ForEach-Object { Write-Log -Message ("    " + [string]$_) }
                                if ($LASTEXITCODE -ne 0) {
                                    Write-Log -Level WARN -Message 'git push 失败：请检查远端地址与凭据'
                                }
                                else {
                                    Write-Log -Message ("已推送（内容变更：{0}）" -f $changed)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    catch {
        Write-Log -Level WARN -Message ("AutoPush 异常：{0}" -f $_.Exception.Message)
    }
    finally {
        Pop-Location
    }
}

# ------------------------------------------------------------------ 收尾清理
$removedLogs = Remove-StaleLogs -Days $RetainDays
if ($removedLogs -gt 0) {
    Write-Log -Message ("已清理 {0} 个超过 {1} 天的旧日志" -f $removedLogs, $RetainDays)
}

$elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
Write-Log -Level STEP -Message ("LexiPress 每日任务结束 · exit={0} · 耗时 {1}s · 日志 {2}" -f $exitCode, $elapsed, $LogFile)
Write-Log -Level STEP -Message ('=' * 68)

exit $exitCode
