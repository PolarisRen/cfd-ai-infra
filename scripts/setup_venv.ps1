# Create an isolated venv and install CFDAutoPipe with pinned ANSYS deps.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup_venv.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path ".venv")) {
    python -m venv .venv
    Write-Host "created .venv"
}

& ".\.venv\Scripts\python.exe" -m pip install -U pip
& ".\.venv\Scripts\python.exe" -m pip install -e ".[ansys]"
& ".\.venv\Scripts\python.exe" -m cfdautopipe detect

Write-Host ""
Write-Host "Done. Activate with:  .\.venv\Scripts\Activate.ps1"
Write-Host "Then run:            python -m cfdautopipe --help"
Write-Host "Local WebUI:         python -m webui.app"
