@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem LexiPress one-click autopublish wrapper. Keep this file pure ASCII.
set "PY=D:\software_env\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" "%~dp0main.py" --autopublish %*
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
