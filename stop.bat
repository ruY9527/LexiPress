@echo off
setlocal EnableExtensions
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop_admin.ps1" %*
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
