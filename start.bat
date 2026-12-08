@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem 默认后台启动；带 --fg 参数切换为前台交互模式。其余参数原样透传。
set "MODE=-Background"
set "ARGS="

:parse
if "%~1"=="" goto run
if /i "%~1"=="--fg" (
    set "MODE="
    shift
    goto parse
)
set "ARGS=%ARGS% "%~1""
shift
goto parse

:run
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_admin.ps1" %MODE% %ARGS%
set "CODE=%ERRORLEVEL%"
echo.
echo [LexiPress] 窗口将在 5 秒后关闭...
timeout /t 5 /nobreak >nul
exit /b %CODE%
