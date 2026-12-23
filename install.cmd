@echo off
rem CFDAutoPipe one-click installer wrapper for Windows.
rem Double-click this file, or run it from a terminal with installer options:
rem   install.cmd -DryRun
rem   install.cmd -WithAnsys
setlocal

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo Installation failed with exit code %RC%. Review the messages above.
)

rem Keep the window open only for an interactive double-click (no arguments).
if "%~1"=="" (
    echo.
    pause
)

endlocal & exit /b %RC%
