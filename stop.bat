@echo off
setlocal EnableExtensions
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop_admin.ps1" %*
set "CODE=%ERRORLEVEL%"
echo.
echo [LexiPress] 窗口将在 5 秒后关闭...
timeout /t 5 /nobreak >nul
exit /b %CODE%
