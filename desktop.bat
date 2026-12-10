@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem LexiPress Desktop launcher (console logs visible). Keep this file pure ASCII.
rem Double-click LexiPressDesktop.vbs instead if you want a console-free window.
set "PY=D:\software_env\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" "%~dp0main.py" --desktop %*
set "CODE=%ERRORLEVEL%"
exit /b %CODE%
