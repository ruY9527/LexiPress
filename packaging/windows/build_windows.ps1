# ===========================================================================
#  LexiPress v3.1 · Windows 一键构建脚本
#
#  产物（全部落在 <repo>\release\）：
#    - LexiPress\LexiPress.exe                    绿色可执行目录（onedir，双击即用）
#    - LexiPress-v<ver>-win64-portable.zip        便携免安装版（内置 portable.flag）
#    - LexiPress-Setup-v<ver>-win64.exe           安装向导（需本机装 Inno Setup 6）
#
#  用法：
#    powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1
#    powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -SkipTests
#    powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -Version 3.2.0
#
#  红线：Python 统一使用 D:\software_env\anaconda3\python.exe（可用 -Python 覆盖），
#        不新建虚拟环境、不修改 requirements-build.txt。
# ===========================================================================

[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Python = "",
    [switch]$SkipTests,
    [switch]$SkipZip,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# 让中文日志在 Windows PowerShell 5.1 控制台正确显示（失败时忽略）
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
$ReleaseDir = Join-Path $ProjectRoot "release"
$AppDir = Join-Path $ReleaseDir "LexiPress"
$BuildDir = Join-Path $ProjectRoot "build"
$SpecFile = Join-Path $ScriptDir "lexipress.spec"
$IssFile = Join-Path $ScriptDir "lexipress.iss"
$VersionInfo = Join-Path $ScriptDir "version_info.txt"
$IconFile = Join-Path $ProjectRoot "assets\lexipress.ico"
$IconScript = Join-Path $ScriptDir "make_icon.py"

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host ("=" * 68) -ForegroundColor DarkGray
    Write-Host ("  " + $Text) -ForegroundColor Cyan
    Write-Host ("=" * 68) -ForegroundColor DarkGray
}

function Write-Ok([string]$Text) { Write-Host ("  [OK]   " + $Text) -ForegroundColor Green }
function Write-Warn2([string]$Text) { Write-Host ("  [WARN] " + $Text) -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host ("  [FAIL] " + $Text) -ForegroundColor Red }

# 运行原生程序并返回退出码。
# PowerShell 5.1 会把原生命令的 stderr 当成 ErrorRecord，配合 $ErrorActionPreference="Stop"
# 会把 PyInstaller / ISCC 的正常 INFO 日志误判为致命错误，因此这里临时放宽并合并输出。
function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$Exe,
        [string[]]$Arguments = @()
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host ("  " + $_) }
        return $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
}

function Get-FileSizeMb([string]$Path) {
    if (Test-Path $Path) {
        $item = Get-Item $Path
        if ($item.PSIsContainer) {
            $bytes = (Get-ChildItem -Path $Path -Recurse -File | Measure-Object -Property Length -Sum).Sum
        } else {
            $bytes = $item.Length
        }
        return [math]::Round($bytes / 1MB, 2)
    }
    return 0
}

# ---------------------------------------------------------------------------
# 0. 选择 Python 解释器（固定使用本机 Anaconda，不建虚拟环境）
# ---------------------------------------------------------------------------
Write-Step "0/8 · 检查构建环境"

if (-not $Python) {
    $candidates = @(
        "D:\software_env\anaconda3\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { $Python = $candidate; break }
    }
}
if (-not $Python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python -or -not (Test-Path $Python)) {
    Write-Err "未找到可用的 Python 解释器。请用 -Python <路径> 指定，例如 -Python D:\software_env\anaconda3\python.exe"
    exit 1
}
Write-Ok ("Python: " + $Python)
$pyVersion = & $Python --version 2>&1
Write-Ok ("版本: " + $pyVersion)

# 版本号单一来源：src\__init__.py 的 __version__
$initFile = Join-Path $ProjectRoot "src\__init__.py"
if (-not $Version) {
    $initText = Get-Content -Path $initFile -Raw -Encoding UTF8
    $match = [regex]::Match($initText, '__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"')
    if ($match.Success) { $Version = $match.Groups[1].Value }
}
if (-not $Version) {
    Write-Err "无法确定版本号：请在 src/__init__.py 中声明 __version__，或用 -Version 指定"
    exit 1
}
Write-Ok ("版本号: v" + $Version)

# ---------------------------------------------------------------------------
# 1. 检查 PyInstaller
# ---------------------------------------------------------------------------
$pyiCheck = & $Python -c "import PyInstaller, sys; print(PyInstaller.__version__)" 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Err "未安装 PyInstaller。请先执行："
    Write-Host ("         " + $Python + " -m pip install pyinstaller") -ForegroundColor Yellow
    exit 1
}
Write-Ok ("PyInstaller: " + $pyiCheck)

# ---------------------------------------------------------------------------
# 2. 校验 / 自动生成 Windows 图标（Pillow）
# ---------------------------------------------------------------------------
Write-Step "1/8 · 校验品牌图标"

if (-not (Test-Path $IconFile)) {
    Write-Warn2 "assets\lexipress.ico 缺失，尝试用 Pillow 自动生成…"
    $iconCode = Invoke-Native -Exe $Python -Arguments @($IconScript)
    if ($iconCode -ne 0 -or -not (Test-Path $IconFile)) {
        Write-Err "图标生成失败：请执行 `"$Python -m pip install pillow`" 后重试，或手工放入 256x256 的 .ico"
        exit 1
    }
}
Write-Ok ("图标: " + $IconFile)

# ---------------------------------------------------------------------------
# 3. 渲染 version_info.txt（让 EXE 文件属性与 __version__ 一致）
# ---------------------------------------------------------------------------
$parts = $Version.Split(".")
while ($parts.Count -lt 4) { $parts += "0" }
$tuple4 = ($parts[0..3] -join ", ")
$text = Get-Content -Path $VersionInfo -Raw -Encoding UTF8
$text = [regex]::Replace($text, "filevers=\([^\)]*\)", "filevers=($tuple4)")
$text = [regex]::Replace($text, "prodvers=\([^\)]*\)", "prodvers=($tuple4)")
$text = [regex]::Replace($text, "StringStruct\('FileVersion', '[^']*'\)", "StringStruct('FileVersion', '$Version.0')")
$text = [regex]::Replace($text, "StringStruct\('ProductVersion', '[^']*'\)", "StringStruct('ProductVersion', '$Version')")
$utf8Bom = New-Object System.Text.UTF8Encoding($true)
[System.IO.File]::WriteAllText($VersionInfo, $text, $utf8Bom)
Write-Ok ("已同步 version_info.txt → v" + $Version)

# ---------------------------------------------------------------------------
# 4. 自检：pytest + --doctor（可 -SkipTests 跳过）
# ---------------------------------------------------------------------------
Write-Step "2/8 · 自检（pytest + --doctor）"

Push-Location $ProjectRoot
try {
    if ($SkipTests) {
        Write-Warn2 "已按 -SkipTests 跳过单元测试与体检（仅建议在 CI 已跑过测试时使用）"
    } else {
        Write-Host "  · 运行 pytest …"
        $testCode = Invoke-Native -Exe $Python -Arguments @("-m", "pytest", "tests", "-q", "-p", "no:cacheprovider")
        if ($testCode -ne 0) {
            Write-Err "pytest 未通过，构建中止（修复后重跑，或用 -SkipTests 临时跳过）"
            exit 1
        }
        Write-Ok "pytest 全部通过"

        Write-Host "  · 运行 python main.py --doctor …"
        $doctorCode = Invoke-Native -Exe $Python -Arguments @("main.py", "--doctor")
        if ($doctorCode -ne 0) {
            Write-Err "doctor 体检未通过（必须 0 失败），构建中止"
            exit 1
        }
        Write-Ok "doctor 体检 0 失败"
    }

    # -----------------------------------------------------------------------
    # 5. 清理旧产物
    # -----------------------------------------------------------------------
    Write-Step "3/8 · 清理旧产物"

    # 用专用助手清理：常规删除被安全策略拦截时自动改名让路，保证 COLLECT 能落到干净目录
    $cleanupScript = Join-Path $ScriptDir "clean_artifacts.py"
    Invoke-Native -Exe $Python -Arguments @($cleanupScript, $BuildDir, $AppDir) | Out-Null
    Write-Ok "已清理 build\ 与 release\LexiPress\（如存在）"
    New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

    # -----------------------------------------------------------------------
    # 6. PyInstaller onedir 打包
    # -----------------------------------------------------------------------
    Write-Step "4/8 · PyInstaller onedir 打包"

    $pyiCode = Invoke-Native -Exe $Python -Arguments @(
        "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", $ReleaseDir, "--workpath", $BuildDir, $SpecFile
    )
    if ($pyiCode -ne 0) {
        Write-Err "PyInstaller 打包失败"
        exit 1
    }
    $exePath = Join-Path $AppDir "LexiPress.exe"
    if (-not (Test-Path $exePath)) {
        Write-Err ("未找到产物：" + $exePath)
        exit 1
    }
    Write-Ok ("已生成 " + $exePath)

    # -----------------------------------------------------------------------
    # 7. 便携版 ZIP（写入 portable.flag，解压即用、数据留在同级目录）
    # -----------------------------------------------------------------------
    Write-Step "5/8 · 生成便携免安装 ZIP"

    $portableZip = Join-Path $ReleaseDir ("LexiPress-v" + $Version + "-win64-portable.zip")
    if ($SkipZip) {
        Write-Warn2 "已按 -SkipZip 跳过便携 ZIP"
    } else {
        $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("lexipress_portable_" + [guid]::NewGuid().ToString("N"))
        $tempApp = Join-Path $tempRoot "LexiPress"
        New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
        Copy-Item -Path $AppDir -Destination $tempApp -Recurse -Force
        Set-Content -Path (Join-Path $tempApp "portable.flag") -Value "portable" -Encoding ASCII -NoNewline
        if (Test-Path $portableZip) {
            Invoke-Native -Exe $Python -Arguments @($cleanupScript, $portableZip) | Out-Null
        }
        Compress-Archive -Path $tempApp -DestinationPath $portableZip -CompressionLevel Optimal
        Invoke-Native -Exe $Python -Arguments @($cleanupScript, $tempRoot) | Out-Null
        Write-Ok ("便携版: " + $portableZip + " （" + (Get-FileSizeMb $portableZip) + " MB）")
    }

    # -----------------------------------------------------------------------
    # 8. Inno Setup 安装向导（可选）
    # -----------------------------------------------------------------------
    Write-Step "6/8 · 生成安装向导（Inno Setup 6）"

    $setupExe = Join-Path $ReleaseDir ("LexiPress-Setup-v" + $Version + "-win64.exe")
    if ($SkipInstaller) {
        Write-Warn2 "已按 -SkipInstaller 跳过安装向导"
    } else {
        $iscc = ""
        $isccCandidates = @(
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        foreach ($candidate in $isccCandidates) {
            if (Test-Path $candidate) { $iscc = $candidate; break }
        }
        if (-not $iscc) {
            $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
            if ($cmd) { $iscc = $cmd.Source }
        }
        if ($iscc) {
            $isccCode = Invoke-Native -Exe $iscc -Arguments @(("/DMyAppVersion=" + $Version), $IssFile)
            if ($isccCode -ne 0) {
                Write-Warn2 "ISCC 编译失败，但 LexiPress.exe 与便携 ZIP 已可直接使用"
            } elseif (Test-Path $setupExe) {
                Write-Ok ("安装向导: " + $setupExe + " （" + (Get-FileSizeMb $setupExe) + " MB）")
            }
        } else {
            Write-Warn2 "未检测到 Inno Setup 6（ISCC.exe）。安装 https://jrsoftware.org/isdl.php 后重跑本脚本即可生成 .exe 安装向导。"
            Write-Warn2 "当前 release\LexiPress\LexiPress.exe 与便携 ZIP 可直接交付验收。"
        }
    }

    # -----------------------------------------------------------------------
    # 9. 产物清单
    # -----------------------------------------------------------------------
    Write-Step "7/8 · 产物清单"

    $rows = @()
    $rows += [pscustomobject]@{ 产物 = "release\LexiPress\LexiPress.exe"; 体积MB = (Get-FileSizeMb (Join-Path $AppDir "LexiPress.exe")) }
    $rows += [pscustomobject]@{ 产物 = "release\LexiPress\ （整个 onedir 目录）"; 体积MB = (Get-FileSizeMb $AppDir) }
    if (Test-Path $portableZip) {
        $rows += [pscustomobject]@{ 产物 = ("release\" + (Split-Path -Leaf $portableZip)); 体积MB = (Get-FileSizeMb $portableZip) }
    }
    if (Test-Path $setupExe) {
        $rows += [pscustomobject]@{ 产物 = ("release\" + (Split-Path -Leaf $setupExe)); 体积MB = (Get-FileSizeMb $setupExe) }
    }
    $rows | Format-Table -AutoSize | Out-String | Write-Host

    Write-Step "8/8 · 完成"
    Write-Host "  下一步验收（无需 Python 环境）：" -ForegroundColor Cyan
    Write-Host ("    1) 便携版：解压 LexiPress-v" + $Version + "-win64-portable.zip 后双击 LexiPress.exe")
    Write-Host ("    2) 体检  ：LexiPress.exe --doctor --debug-console")
    Write-Host ("    3) 安装版：运行 LexiPress-Setup-v" + $Version + "-win64.exe（默认装到 %LOCALAPPDATA%\Programs\LexiPress）")
    Write-Host ""
    exit 0
}
finally {
    Pop-Location
}
