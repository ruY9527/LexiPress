@echo off
setlocal EnableExtensions
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\lexipress.ps1" %*
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
