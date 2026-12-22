@echo off
rem WebUI launcher that works even when the PowerShell execution policy is Restricted.
rem Usage:  webui\run.cmd                 (foreground, Ctrl+C to stop)
rem         webui\run.cmd -Background     (detached, returns immediately)
rem         webui\run.cmd -Status
rem         webui\run.cmd -Stop
rem         webui\run.cmd -Restart -Open
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
exit /b %ERRORLEVEL%
