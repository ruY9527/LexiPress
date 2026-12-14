@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem LexiPress Daily Autopilot: autopublish top 5 + best 1 Xiaohongshu creator pack.
rem Keep this file pure ASCII (no Chinese or UTF-8 BOM).
set "PY=D:\software_env\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

if "%~1"=="" (
  "%PY%" "%~dp0main.py" --daily-run --top 5 --open-folder
) else (
  "%PY%" "%~dp0main.py" --daily-run %*
)
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
