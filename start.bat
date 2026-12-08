@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Default: run admin server in background; pass --fg for foreground mode.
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
exit /b %CODE%
