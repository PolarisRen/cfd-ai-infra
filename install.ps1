<#
.SYNOPSIS
  CFDAutoPipe one-command installer for Windows.

.DESCRIPTION
  Creates (or reuses) a project-local .venv, upgrades pip, installs CFDAutoPipe
  in editable mode, then runs a version check and the offline knowledge-library
  validation. It never starts Fluent/ANSYS, approves a run or writes run data.

.PARAMETER CoreOnly
  Install only the core dependencies (-e .).

.PARAMETER WithAnsys
  Add the Ansys Python extras (ansys,prime). A separately licensed local ANSYS
  installation is still required; this only installs Python packages.

.PARAMETER All
  Install every optional extra: ansys, prime, mechanical, mcp, report, viz.

.PARAMETER DryRun
  Print the commands that would run, without creating or changing anything.

.PARAMETER NoUpgradePip
  Skip the optional "pip install --upgrade pip" step.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

.EXAMPLE
  .\install.ps1 -WithAnsys

.EXAMPLE
  .\install.ps1 -CoreOnly -DryRun

.NOTES
  Compatible with Windows PowerShell 5.1 and PowerShell 7+.
  See INSTALL.en.md for prerequisites and troubleshooting.
#>
[CmdletBinding()]
param(
    [switch]$CoreOnly,
    [switch]$WithAnsys,
    [switch]$All,
    [switch]$DryRun,
    [switch]$NoUpgradePip
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Info {
    param([string]$Message)
    Write-Host "[install] $Message"
}

function Write-Warn {
    param([string]$Message)
    Write-Host "[warn] $Message" -ForegroundColor Yellow
}

function Fail {
    param([string]$Message)
    throw $Message
}

function Format-Arg {
    param([string]$Value)
    if ($Value -match '[\s"\[\]]') {
        return '"' + ($Value -replace '"', '\"') + '"'
    }
    return $Value
}

function Format-Command {
    param([string]$Exe, [string[]]$Arguments)
    $parts = @($Exe)
    foreach ($a in $Arguments) { $parts += (Format-Arg $a) }
    return ($parts -join ' ')
}

function Invoke-Native {
    param([string]$Description, [string]$Exe, [string[]]$Arguments)
    Write-Info $Description
    Write-Info ("  " + (Format-Command $Exe $Arguments))
    & $Exe @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw ("{0} failed (exit code {1})." -f $Description, $code)
    }
}

function Get-PythonInfo {
    # Runs a read-only probe. Returns $null when the candidate is unusable.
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
    $ok = $ver -ge [version]'3.10'
    return [pscustomobject]@{
        Exe    = $Exe
        Prefix = $PrefixArgs
        Version = $ver
        Text   = $text
        Ok     = $ok
        Path   = $cmd.Source
    }
}

$exitCode = 1
$oldLocation = Get-Location
try {
    $repoRoot = $PSScriptRoot
    $manifest = Join-Path $repoRoot 'pyproject.toml'
    if (-not (Test-Path -LiteralPath $manifest)) {
        Fail "pyproject.toml was not found next to install.ps1 ($repoRoot). Run the installer from a repository checkout."
    }
    Push-Location -LiteralPath $repoRoot

    # --- option validation -------------------------------------------------
    if ($CoreOnly -and ($WithAnsys -or $All)) {
        Fail "-CoreOnly cannot be combined with -WithAnsys or -All."
    }
    if ($WithAnsys -and $All) {
        Fail "-WithAnsys and -All are mutually exclusive; use -All to install every extra (including mechanical)."
    }
    if ($All) {
        $extras = @('ansys', 'prime', 'mechanical', 'mcp', 'report', 'viz')
        $modeLabel = 'All extras (ansys,prime,mechanical,mcp,report,viz)'
    } elseif ($WithAnsys) {
        $extras = @('ansys', 'prime', 'mcp', 'report', 'viz')
        $modeLabel = 'Core + recommended extras + ANSYS (ansys,prime,mcp,report,viz)'
    } elseif ($CoreOnly) {
        $extras = @()
        $modeLabel = 'Core only (.)'
    } else {
        $extras = @('mcp', 'report', 'viz')
        $modeLabel = 'Default: core + recommended extras (mcp,report,viz)'
    }
    if ($extras.Count -eq 0) {
        $installSpec = '.'
    } else {
        $installSpec = '.[' + ($extras -join ',') + ']'
    }

    Write-Info "CFDAutoPipe installer"
    Write-Info "Repository: $repoRoot"
    Write-Info "Mode: $modeLabel"

    if ($WithAnsys -or $All) {
        Write-Warn "ANSYS mode installs Python client packages only. A separately licensed local ANSYS installation and working licence configuration are still required; this installer does not install ANSYS, configure a licence server or check out a licence."
    }

    # --- Python discovery (read-only) -------------------------------------
    $foundOld = @()
    $basePython = $null
    $candidates = @(
        @{ Exe = 'py';       Prefix = @('-3') },
        @{ Exe = 'python';   Prefix = @() },
        @{ Exe = 'python3';  Prefix = @() }
    )
    foreach ($c in $candidates) {
        $info = Get-PythonInfo -Exe $c.Exe -PrefixArgs $c.Prefix
        if ($null -ne $info) {
            if ($info.Ok) {
                $basePython = $info
                break
            }
            $foundOld += ("{0} {1}" -f $info.Text, $c.Exe)
        }
    }

    $baseDisplay = $null
    if ($null -ne $basePython) {
        $baseDisplay = (@($basePython.Exe) + $basePython.Prefix) -join ' '
        Write-Info ("Python {0} detected ({1})." -f $basePython.Text, $baseDisplay)
    } else {
        $oldText = ''
        if ($foundOld.Count -gt 0) { $oldText = ' Found older Python: ' + ($foundOld -join ', ') + '.' }
        if ($DryRun) {
            Write-Warn ("Python 3.10+ was not detected. A real run would stop here.{0} Install Python 3.10 or newer from https://www.python.org/downloads/ and re-run." -f $oldText)
            $baseDisplay = 'py -3'
        } else {
            Fail ("Python 3.10 or newer was not found.{0} Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') or from the Microsoft Store, open a new terminal and re-run install.cmd." -f $oldText)
        }
    }

    # --- existing .venv handling (never delete or overwrite) --------------
    $venvDir = Join-Path $repoRoot '.venv'
    $venvPython = Join-Path $venvDir 'Scripts\python.exe'
    $reuseVenv = $false
    $venvExists = Test-Path -LiteralPath $venvDir
    if ($venvExists) {
        if (Test-Path -LiteralPath $venvPython) {
            $venvInfo = Get-PythonInfo -Exe $venvPython -PrefixArgs @()
            if ($null -ne $venvInfo -and $venvInfo.Ok) {
                $reuseVenv = $true
                Write-Info ("Reusing existing virtual environment: .venv (Python {0})." -f $venvInfo.Text)
            } else {
                $foundVer = 'an unknown or broken Python'
                if ($null -ne $venvInfo) { $foundVer = 'Python ' + $venvInfo.Text }
                if ($DryRun) {
                    Write-Warn ("Existing .venv reports {0}; a real run would stop without modifying it. Rename or remove .venv manually, then re-run." -f $foundVer)
                    $reuseVenv = $true
                } else {
                    Fail ("Existing .venv reports {0}, but Python 3.10+ is required. To avoid overwriting your environment, this installer will not recreate it. Rename or remove .venv manually, then re-run install.cmd." -f $foundVer)
                }
            }
        } else {
            if ($DryRun) {
                Write-Warn "A .venv directory exists without .venv\Scripts\python.exe; a real run would stop without modifying it. Rename or remove .venv manually, then re-run."
            } else {
                Fail "A .venv directory exists but .venv\Scripts\python.exe is missing. To avoid overwriting your environment, this installer will not recreate it. Rename or remove .venv manually, then re-run install.cmd."
            }
        }
    }

    $venvDisplay = '.\.venv\Scripts\python.exe'
    $pipUpgradeArgs = @('-m', 'pip', 'install', '--upgrade', 'pip')
    $installArgs = @('-m', 'pip', 'install', '-e', $installSpec)
    $versionArgs = @('-m', 'cfdautopipe', '--version')
    $validatorRel = 'scripts\validate_problem_library.py'
    $validatorPath = Join-Path $repoRoot $validatorRel
    $validatorArgs = @($validatorRel, '--ci')
    $hasValidator = Test-Path -LiteralPath $validatorPath

    if ($DryRun) {
        Write-Host ""
        Write-Info "[DRY-RUN] No files, environments or packages will be modified."
        Write-Info "Commands that would run:"
        if (-not $reuseVenv) {
            Write-Host ("  " + (Format-Command $baseDisplay (@('-m', 'venv', '.venv'))))
        } else {
            Write-Host "  # reuse existing .venv"
        }
        if (-not $NoUpgradePip) {
            Write-Host ("  " + (Format-Command $venvDisplay $pipUpgradeArgs))
        } else {
            Write-Host "  # pip upgrade skipped (-NoUpgradePip)"
        }
        Write-Host ("  " + (Format-Command $venvDisplay $installArgs))
        Write-Host ("  " + (Format-Command $venvDisplay $versionArgs))
        if ($hasValidator) {
            Write-Host ("  " + (Format-Command $venvDisplay $validatorArgs))
        } else {
            Write-Host ("  # offline knowledge-library validator not found: " + $validatorRel)
        }
        Write-Host ""
        Write-Info "Next steps after installation:"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe detect"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe --help"
        Write-Host "  .\.venv\Scripts\python.exe -m webui.app  (or .\webui\run.cmd)"
        Write-Host "  (MCP server entry point: cfdautopipe-mcp, installed with the mcp extra)"
        Write-Info "Dry run complete. Nothing was changed."
        $exitCode = 0
    } else {
        if (-not $reuseVenv) {
            Invoke-Native "Creating virtual environment .venv" $basePython.Exe (@($basePython.Prefix) + @('-m', 'venv', '.venv'))
        }
        if (-not (Test-Path -LiteralPath $venvPython)) {
            Fail ".venv\Scripts\python.exe was not created. Remove the incomplete .venv manually, check your Python installation, and re-run."
        }

        if ($NoUpgradePip) {
            Write-Info "Skipping pip upgrade (-NoUpgradePip)."
        } else {
            try {
                Invoke-Native "Upgrading pip inside .venv" $venvPython $pipUpgradeArgs
            } catch {
                Fail ("pip upgrade failed: {0} Check network/proxy/PyPI access, or re-run with -NoUpgradePip. See INSTALL.en.md (Troubleshooting)." -f $_.Exception.Message)
            }
        }

        try {
            Invoke-Native ("Installing CFDAutoPipe: " + $installSpec) $venvPython $installArgs
        } catch {
            $extraHint = ''
            if ($WithAnsys -or $All) {
                $extraHint = ' ANSYS extras also need a compatible Python version and network access; if they fail, retry with -CoreOnly or without -WithAnsys.'
            }
            Fail ("Package installation failed: {0} Check network/proxy/PyPI mirror settings.{1} See INSTALL.en.md (Troubleshooting)." -f $_.Exception.Message, $extraHint)
        }

        try {
            $versionOutput = & $venvPython @versionArgs
            $versionCode = $LASTEXITCODE
        } catch {
            Fail ("Could not run 'cfdautopipe --version': {0}" -f $_.Exception.Message)
        }
        if ($versionCode -ne 0) {
            Fail ("Installed, but 'cfdautopipe --version' failed (exit code {0}). Inspect the output above and see INSTALL.en.md." -f $versionCode)
        }
        Write-Info ("Version check: " + (([string]($versionOutput)) -join ' '))

        if ($hasValidator) {
            Write-Info "Validating the offline knowledge library (no solver is started)"
            & $venvPython @validatorArgs
            $validatorCode = $LASTEXITCODE
            if ($validatorCode -ne 0) {
                Fail ("Knowledge-library validation failed (exit code {0}). Run '.venv\Scripts\python.exe scripts\validate_problem_library.py --ci' to inspect." -f $validatorCode)
            }
            Write-Info "Offline knowledge-library validation passed."
        } else {
            Write-Warn ("Offline knowledge-library validator not found: {0} (skipped)." -f $validatorRel)
        }

        Write-Host ""
        Write-Host "Installation complete." -ForegroundColor Green
        Write-Host "Next steps (read-only/offline by default):"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe detect"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml"
        Write-Host "  .\.venv\Scripts\python.exe -m cfdautopipe --help"
        Write-Host "  .\.venv\Scripts\python.exe -m webui.app  (or .\webui\run.cmd)"
        Write-Host "  MCP server entry point: .\.venv\Scripts\cfdautopipe-mcp.exe (mcp extra installed by default)"
        Write-Host "  Optional offline test suite: .\.venv\Scripts\python.exe -u scripts\run_all_tests.py"
        Write-Host ""
        Write-Host "No solver was started and no run was approved. Real meshing/solving still requires"
        Write-Host "explicit user approval and a separately licensed local ANSYS installation."
        Write-Host "The optional DSH host adapter under integrations\ is not installed or configured by this script."
        Write-Host "Docs: INSTALL.md (简体中文) / INSTALL.en.md (English)"
        $exitCode = 0
    }
} catch {
    Write-Host ""
    Write-Host ("[ERROR] " + $_.Exception.Message) -ForegroundColor Red
    Write-Host "Hint: see INSTALL.en.md (English, Troubleshooting) or INSTALL.md (简体中文)."
    Write-Host "No solver was started. Nothing outside the project .venv was changed by this installer."
    $exitCode = 1
} finally {
    try { Pop-Location } catch { }
}
exit $exitCode
