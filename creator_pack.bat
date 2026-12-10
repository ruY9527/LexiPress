@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem LexiPress DailyCreatorKit one-click wrapper. Keep this file pure ASCII.
set "PY=D:\software_env\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

if "%~1"=="" (
  "%PY%" "%~dp0main.py" --creator-pack --open-folder
) else (
  "%PY%" "%~dp0main.py" --creator-pack %*
)
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
