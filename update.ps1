<#
.SYNOPSIS
  Safe updater entry point for CFDAutoPipe on Windows.

.DESCRIPTION
  Checks the latest published release/tag and updates this git clone only when
  asked to. Calls scripts/update_cfdautopipe.py (standard-library Python).

  Without arguments: run a read-only check; if an update is available, ask for
  confirmation before applying it. It never updates without confirmation and
  never starts ANSYS/Fluent or touches user data/reports.

.PARAMETER Check
  Only check the current version against the latest published version.

.PARAMETER Apply
  Apply the safe update without a prompt. Requires a clean git clone.

.PARAMETER DryRun
  Print the planned fetch/checkout/reinstall commands; change nothing.

.PARAMETER CoreOnly
  Reinstall core only (pip install -e .).

.PARAMETER WithAnsys
  Reinstall core + recommended extras + ANSYS extras (ansys,prime,mcp,report,viz).

.PARAMETER All
  Reinstall every optional extra (ansys,prime,mechanical,mcp,report,viz).

.EXAMPLE
  .\update.ps1
  .\update.ps1 -Check
  .\update.ps1 -Apply
  .\update.ps1 -Apply -DryRun
  .\update.ps1 -WithAnsys

.NOTES
  Compatible with Windows PowerShell 5.1 and PowerShell 7+.
  See docs/UPDATING.en.md (English) and docs/UPDATING.md (简体中文).
#>
[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$Apply,
    [switch]$DryRun,
    [switch]$CoreOnly,
    [switch]$WithAnsys,
    [switch]$All
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Info {
    param([string]$Message)
    Write-Host "[update] $Message"
}

function Fail {
    param([string]$Message, [int]$Code = 1)
    Write-Host "[ERROR] $Message" -ForegroundColor Red
    exit $Code
}

function Get-PythonInfo {
    # Read-only probe. Returns $null when the candidate is unusable.
    param([string]$Exe, [string[]]$PrefixArgs)
    $cmd = Get-Command $Exe -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { return $null }
    $probe = "import sys; print('%d.%d.%d' % sys.version_info[:3])"
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $out = & $Exe @($PrefixArgs + @('-c', $probe)) 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldEap
    }
    if ($code -ne 0) { return $null }
    $text = [string]($out | Select-Object -First 1)
    $text = $text.Trim()
    if ($text -notmatch '^(\d+)\.(\d+)\.(\d+)$') { return $null }
    $ver = New-Object System.Version([int]$Matches[1], [int]$Matches[2], [int]$Matches[3])
    return [pscustomobject]@{
        Exe     = $Exe
        Prefix  = $PrefixArgs
        Version = $ver
        Text    = $text
        Ok      = ($ver -ge [version]'3.10')
    }
}

function Find-Python {
    param([string]$RepoRoot)
    $candidates = @()
    $venvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        $candidates += @{ Exe = $venvPython; Prefix = @() }
    }
    $candidates += @{ Exe = 'py'; Prefix = @('-3') }
    $candidates += @{ Exe = 'python'; Prefix = @() }
    $candidates += @{ Exe = 'python3'; Prefix = @() }
    $foundOld = @()
    foreach ($c in $candidates) {
        $info = Get-PythonInfo -Exe $c.Exe -PrefixArgs $c.Prefix
        if ($null -ne $info) {
            if ($info.Ok) { return $info }
            $foundOld += ("{0} ({1})" -f $c.Exe, $info.Text)
        }
    }
    $oldText = ''
    if ($foundOld.Count -gt 0) { $oldText = ' Found older Python: ' + ($foundOld -join ', ') + '.' }
    Fail ("Python 3.10 or newer was not found.{0} Run install.cmd first or install Python from https://www.python.org/downloads/." -f $oldText) 2
}

function Invoke-UpdateScript {
    param(
        [string]$PythonExe,
        [string[]]$PythonPrefix,
        [string]$ScriptPath,
        [string[]]$ScriptArguments
    )
    # Capture both native streams so they are displayed as host text and do not
    # leak into this function's return value (which must be only the exit code).
    $lines = @()
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = & $PythonExe @($PythonPrefix + @($ScriptPath) + $ScriptArguments) 2>&1 | ForEach-Object { [string]$_ }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldEap
    }
    foreach ($line in $lines) { Write-Host $line }
    return $code
}

function Get-ModeArguments {
    if ($CoreOnly) { return '--core-only' }
    if ($WithAnsys) { return '--with-ansys' }
    if ($All) { return '--all' }
    return $null
}

if ($Check -and $Apply) {
    Fail '-Check and -Apply cannot be combined. Use -Check to inspect, or -Apply to update.' 2
}
if ($Check -and $DryRun) {
    Fail '-Check and -DryRun cannot be combined. Use -Check for a read-only check.' 2
}

$repoRoot = $PSScriptRoot
$scriptPath = Join-Path $repoRoot 'scripts\update_cfdautopipe.py'
if (-not (Test-Path -LiteralPath $scriptPath)) {
    Fail ("Updater script not found: {0}. Run update.ps1 from the repository root." -f $scriptPath) 2
}
if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'pyproject.toml'))) {
    Fail ("pyproject.toml was not found next to update.ps1 ({0})." -f $repoRoot) 2
}

$python = Find-Python -RepoRoot $repoRoot
$modeArgs = @()
$mode = Get-ModeArguments
if ($null -ne $mode) { $modeArgs = @($mode) }

$oldLocation = Get-Location
try {
    Push-Location -LiteralPath $repoRoot

    if ($Check) {
        Write-Info ("Using Python {0} ({1})" -f $python.Text, $python.Exe)
        $code = Invoke-UpdateScript -PythonExe $python.Exe -PythonPrefix $python.Prefix -ScriptPath $scriptPath -ScriptArguments @('--check')
        exit $code
    }

    if ($DryRun) {
        Write-Info ("Using Python {0} ({1})" -f $python.Text, $python.Exe)
        $code = Invoke-UpdateScript -PythonExe $python.Exe -PythonPrefix $python.Prefix -ScriptPath $scriptPath -ScriptArguments (@('--apply', '--dry-run') + $modeArgs)
        exit $code
    }

    if ($Apply) {
        Write-Info ("Using Python {0} ({1})" -f $python.Text, $python.Exe)
        $code = Invoke-UpdateScript -PythonExe $python.Exe -PythonPrefix $python.Prefix -ScriptPath $scriptPath -ScriptArguments (@('--apply') + $modeArgs)
        exit $code
    }

    # Default: read-only check first, then ask for explicit confirmation.
    Write-Info ("Using Python {0} ({1})" -f $python.Text, $python.Exe)
    $checkLines = @()
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $checkLines = & $python.Exe @($python.Prefix + @($scriptPath, '--check') + $modeArgs) 2>&1 | ForEach-Object { [string]$_ }
        $checkCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldEap
    }
    foreach ($line in $checkLines) { Write-Host $line }
    if ($checkCode -ne 0) {
        Write-Info 'Update check did not succeed; no update was applied.'
        exit $checkCode
    }
    $checkText = ($checkLines -join "`n")
    if ($checkText -notmatch 'Update available:') {
        exit 0
    }

    $interactive = $true
    try { $interactive = -not [Console]::IsInputRedirected } catch { $interactive = $true }
    if (-not $interactive) {
        Write-Info 'An update is available, but input is not interactive. Re-run with -Apply to update.'
        exit 0
    }
    $answer = Read-Host 'Apply update now? [y/N]'
    if ([string]$answer -match '^\s*(y|yes)\s*$') {
        Write-Info 'Applying update...'
        $code = Invoke-UpdateScript -PythonExe $python.Exe -PythonPrefix $python.Prefix -ScriptPath $scriptPath -ScriptArguments (@('--apply') + $modeArgs)
        if ($code -ne 0) {
            Write-Info 'Update failed. Follow the rollback steps printed above; no reset was run automatically.'
        }
        exit $code
    }
    Write-Info 'Update not applied.'
    exit 0
} catch {
    Write-Host ("[ERROR] " + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'Hint: see docs/UPDATING.en.md (English) or docs/UPDATING.md (简体中文).'
    exit 1
} finally {
    try { Pop-Location } catch { }
}
