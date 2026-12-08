<#
.SYNOPSIS
    LexiPress 启动与运维脚本公共函数库。

.DESCRIPTION
    提供项目根目录定位、UTF-8 控制台初始化、conda base Python 探测、settings.yaml 轻量解析、
    Admin 健康探活、端口占用查询与 logs/admin.pid 读写工具。
    本文件必须保持 UTF-8 with BOM，以兼容 Windows PowerShell 5.1 与 PowerShell 7+。
#>
Set-StrictMode -Version Latest

$script:LexiPressCommonDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Get-LexiPressRoot {
    # 返回 LexiPress 项目根目录绝对路径，并校验 main.py 存在。
    $root = Split-Path -Parent $script:LexiPressCommonDir
    if (-not (Test-Path -LiteralPath (Join-Path $root 'main.py') -PathType Leaf)) {
        throw "无法定位 LexiPress 根目录：找不到 $root\main.py"
    }
    return (Resolve-Path -LiteralPath $root).Path
}

function Initialize-Utf8Console {
    # 统一设置 Python 与控制台的 UTF-8 输出，消除 Windows GBK 中文乱码。
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    # Invoke-WebRequest 在 PowerShell 5.1 默认绘制进度条，健康探活时会产生大量噪音。
    $script:ProgressPreference = 'SilentlyContinue'

    try {
        $utf8 = [System.Text.UTF8Encoding]::new($false)
        [Console]::OutputEncoding = $utf8
        $OutputEncoding = $utf8
    }
    catch {
        # 输出被重定向或控制台不允许修改编码时静默跳过，环境变量已足够保证 Python 侧 UTF-8。
    }
}

function Resolve-LexiPressPython {
    <#
    .SYNOPSIS
        按固定优先级定位 conda base Python（绝不新建虚拟环境）。
    .PARAMETER Explicit
        显式指定的 Python 路径，最高优先级。
    #>
    [CmdletBinding()]
    param(
        [string]$Explicit = ''
    )

    if ($Explicit) {
        if (Test-Path -LiteralPath $Explicit -PathType Leaf) {
            return (Resolve-Path -LiteralPath $Explicit).Path
        }
        throw "指定的 Python 不存在：$Explicit"
    }

    $candidates = New-Object System.Collections.Generic.List[string]

    $envPython = [Environment]::GetEnvironmentVariable('LEXIPRESS_PYTHON')
    if ($envPython) { $candidates.Add($envPython) }

    # 本机约定的 conda base 解释器，优先复用，不创建 venv。
    $candidates.Add('D:\software_env\anaconda3\python.exe')

    foreach ($var in @('CONDA_PREFIX', 'CONDA_BASE', 'CONDA_ROOT')) {
        $value = [Environment]::GetEnvironmentVariable($var)
        if ($value) {
            $candidates.Add((Join-Path $value 'python.exe'))
            $candidates.Add((Join-Path $value 'envs\base\python.exe'))
        }
    }

    $conda = Get-Command conda -CommandType Application -ErrorAction SilentlyContinue
    if ($conda -and $conda.Source) {
        $condaRoot = Split-Path -Parent (Split-Path -Parent $conda.Source)
        $candidates.Add((Join-Path $condaRoot 'python.exe'))
        $candidates.Add((Join-Path $condaRoot 'envs\base\python.exe'))
    }

    $candidates.Add('C:\ProgramData\anaconda3\python.exe')
    $candidates.Add('C:\ProgramData\miniconda3\python.exe')
    $userHome = [Environment]::GetFolderPath('UserProfile')
    if ($userHome) {
        $candidates.Add((Join-Path $userHome 'anaconda3\python.exe'))
        $candidates.Add((Join-Path $userHome 'miniconda3\python.exe'))
    }

    $pathPython = Get-Command python -CommandType Application -ErrorAction SilentlyContinue
    if ($pathPython -and $pathPython.Source) { $candidates.Add($pathPython.Source) }

    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    throw '未能定位 Python 解释器。请用 -Python 显式指定，例如 -Python D:\software_env\anaconda3\python.exe'
}

function Start-LexiPressBackgroundProcess {
    <#
    .SYNOPSIS
        以隐藏窗口启动后台 Python，并将 stdout/stderr 重定向到指定日志文件。
    .DESCRIPTION
        某些 Windows 会话同时存在 HTTP_PROXY / http_proxy 等大小写重复变量，
        PowerShell 5.1 的 Start-Process 在复制环境时会因大小写冲突抛异常。
        这里先归一化代理变量再启动，启动完成后恢复原环境，不影响脚本其余逻辑。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$StandardOutputPath,
        [Parameter(Mandatory = $true)][string]$StandardErrorPath
    )

    $proxyKeys = @(
        [Environment]::GetEnvironmentVariables().Keys | Where-Object {
            $_ -match '(?i)^(http_proxy|https_proxy|no_proxy|all_proxy)$'
        }
    )
    $proxyEntries = @()
    foreach ($key in $proxyKeys) {
        $proxyEntries += [pscustomobject]@{
            Key   = $key
            Value = [string][Environment]::GetEnvironmentVariable($key)
        }
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }

    $canonical = @{}
    foreach ($entry in $proxyEntries) {
        $name = $entry.Key.ToUpperInvariant()
        if (-not $canonical.ContainsKey($name)) { $canonical[$name] = $entry.Value }
    }
    foreach ($name in $canonical.Keys) {
        [Environment]::SetEnvironmentVariable($name, $canonical[$name], 'Process')
    }

    try {
        return Start-Process -FilePath $FilePath -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory `
            -WindowStyle Hidden -RedirectStandardOutput $StandardOutputPath `
            -RedirectStandardError $StandardErrorPath -PassThru -ErrorAction Stop
    }
    finally {
        foreach ($name in $canonical.Keys) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
        foreach ($entry in $proxyEntries) {
            [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
        }
    }
}

function Get-LexiPressConfig {
    <#
    .SYNOPSIS
        轻量扫描 config/settings.yaml，提取 admin.host / admin.port / site.base_url。
    .DESCRIPTION
        不启动 Python、不依赖 PyYAML。缺失时回退 127.0.0.1 / 8088 / /LexiPress。
    #>
    [CmdletBinding()]
    param()

    $root = Get-LexiPressRoot
    $file = Join-Path $root 'config\settings.yaml'
    $hostValue = '127.0.0.1'
    $portValue = 8088
    $baseUrl = '/LexiPress'

    if (Test-Path -LiteralPath $file -PathType Leaf) {
        $section = ''
        $lines = [System.IO.File]::ReadAllLines($file, [System.Text.Encoding]::UTF8)
        foreach ($line in $lines) {
            if ($line -match '^\s*(#|$)') { continue }

            if ($line -match '^([^\s#][^:]*):\s*(.*)$') {
                $section = $Matches[1].Trim()
                continue
            }

            if ($line -match '^\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$') {
                $key = $Matches[1]
                $raw = $Matches[2]
                $raw = ($raw -replace '\s+#.*$', '').Trim()
                if ($raw.Length -ge 2 -and $raw.StartsWith('"') -and $raw.EndsWith('"')) {
                    $raw = $raw.Substring(1, $raw.Length - 2)
                }
                elseif ($raw.Length -ge 2 -and $raw.StartsWith("'") -and $raw.EndsWith("'")) {
                    $raw = $raw.Substring(1, $raw.Length - 2)
                }

                if ($section -eq 'admin' -and $key -eq 'host' -and $raw) {
                    $hostValue = $raw
                }
                elseif ($section -eq 'admin' -and $key -eq 'port') {
                    $parsedPort = 0
                    if ([int]::TryParse($raw, [ref]$parsedPort) -and $parsedPort -gt 0 -and $parsedPort -lt 65536) {
                        $portValue = $parsedPort
                    }
                }
                elseif ($section -eq 'site' -and $key -eq 'base_url') {
                    $baseUrl = $raw
                }
            }
        }
    }

    $baseUrl = $baseUrl.Trim()
    if ($baseUrl -eq '/' -or $baseUrl -eq '') {
        $baseUrl = ''
    }
    else {
        $baseUrl = '/' + $baseUrl.Trim('/')
    }

    return @{
        Host    = $hostValue
        Port    = $portValue
        BaseUrl = $baseUrl
    }
}

function Test-AdminHealth {
    <#
    .SYNOPSIS
        请求 http://{host}:{port}/api/dashboard 判断 LexiPress Admin 是否就绪。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$HostName,
        [Parameter(Mandatory = $true)][int]$Port,
        [int]$TimeoutSec = 2
    )

    $probeHost = $HostName
    if ($probeHost -in @('0.0.0.0', '::', '[::]', '*')) { $probeHost = '127.0.0.1' }
    $uri = 'http://{0}:{1}/api/dashboard' -f $probeHost, $Port

    try {
        $response = Invoke-WebRequest -Uri $uri -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        $code = [int]$response.StatusCode
        return ($code -ge 200 -and $code -lt 300)
    }
    catch {
        return $false
    }
}

function Get-PortOwnerPid {
    <#
    .SYNOPSIS
        查询监听指定 TCP 端口的进程 PID 与进程名。
    .OUTPUTS
        PSCustomObject[]，每个对象含 Pid / ProcessName。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][int]$Port
    )

    $owners = @{}

    $addOwner = {
        param([int]$OwnerId)
        if ($OwnerId -le 0 -or $owners.ContainsKey($OwnerId)) { return }
        $processName = ''
        $proc = Get-Process -Id $OwnerId -ErrorAction SilentlyContinue
        if ($proc) { $processName = $proc.ProcessName }
        $owners[$OwnerId] = [pscustomobject]@{
            Pid         = $OwnerId
            ProcessName = $processName
        }
    }

    try {
        $connections = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
        foreach ($connection in $connections) {
            & $addOwner ([int]$connection.OwningProcess)
        }
    }
    catch {
        $lines = @(netstat -ano -p TCP 2>$null)
        foreach ($line in $lines) {
            if ($line -match (':{0}\s+\S+\s+LISTENING\s+(\d+)' -f $Port)) {
                & $addOwner ([int]$Matches[1])
            }
        }
    }

    return @($owners.Values)
}

function Get-AdminPidFile {
    return (Join-Path (Get-LexiPressRoot) 'logs\admin.pid')
}

function Read-AdminPid {
    $file = Get-AdminPidFile
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return 0 }

    try {
        $text = [System.IO.File]::ReadAllText($file).Trim()
    }
    catch {
        return 0
    }

    $value = 0
    if ([int]::TryParse($text, [ref]$value) -and $value -gt 0) { return $value }
    return 0
}

function Write-AdminPid {
    param([Parameter(Mandatory = $true)][int]$ProcessId)

    $file = Get-AdminPidFile
    $dir = Split-Path -Parent $file
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($file, [string]$ProcessId, [System.Text.ASCIIEncoding]::new())
}

function Clear-AdminPid {
    $file = Get-AdminPidFile
    if (Test-Path -LiteralPath $file -PathType Leaf) {
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}
