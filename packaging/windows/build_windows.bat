@echo off
rem ===========================================================================
rem  LexiPress v3.1 - Windows build entry (pure ASCII, double-click friendly)
rem
rem  All real logic lives in build_windows.ps1 (same folder).
rem  Common switches:
rem     build_windows.bat -SkipTests
rem     build_windows.bat -Version 3.2.0
rem     build_windows.bat -SkipInstaller
rem ===========================================================================
setlocal
set "SCRIPT_DIR=%~dp0"
set "PS1=%SCRIPT_DIR%build_windows.ps1"

if not exist "%PS1%" (
  echo [FAIL] build_windows.ps1 not found: %PS1%
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
set "CODE=%ERRORLEVEL%"

if not "%CODE%"=="0" (
  echo.
  echo [FAIL] build finished with exit code %CODE%
) else (
  echo.
  echo [OK] build finished. See release\ for artifacts.
)
pause
exit /b %CODE%
