@echo off
rem CFDAutoPipe safe updater wrapper for Windows.
rem Double-click this file for a check + confirmation prompt, or run it from a
rem terminal with options:
rem   update.cmd -Check
rem   update.cmd -Apply
rem   update.cmd -Apply -DryRun
rem   update.cmd -Apply -WithAnsys
rem No update is applied without confirmation or an explicit -Apply.
setlocal

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo Update did not complete successfully, exit code %RC%. Review the messages above.
)

rem Keep the window open only for an interactive double-click (no arguments).
if "%~1"=="" (
    echo.
    pause
)

endlocal & exit /b %RC%
