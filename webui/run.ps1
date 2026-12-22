<#
.SYNOPSIS
    启动 / 停止 / 查看 CFDAutoPipe WebUI（NiceGUI，默认 8080）。

.DESCRIPTION
    不用记 python 路径和参数：脚本自己找 .venv、自己判断端口占用、自己写日志和 PID。
    默认前台运行（Ctrl+C 停止）；-Background 后台运行并记下 PID；-Stop 停止；-Status 查看。

.EXAMPLE
    .\webui\run.ps1                 # 前台启动（Ctrl+C 结束）
    .\webui\run.ps1 -Background     # 后台启动，返回后浏览器可用
    .\webui\run.ps1 -Status         # 看端口、PID、最近日志、HTTP 探测
    .\webui\run.ps1 -Stop           # 停止后台实例
    .\webui\run.ps1 -Restart        # 停止再后台启动
#>
param(
    [switch]$Background,
    [switch]$Stop,
    [switch]$Status,
    [switch]$Restart,
    [int]$Port = 8080,
    [switch]$Open
)

$ErrorActionPreference = 'Stop'

# Locate the script directory WITHOUT trusting $PSScriptRoot: under `powershell -File` (and in
# some 5.1 hosts) it can come back empty, which made Join-Path fail before anything ran.
$ScriptDir = $PSScriptRoot
if ([string]::IsNullOrEmpty($ScriptDir)) { $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if ([string]::IsNullOrEmpty($ScriptDir)) { $ScriptDir = (Get-Location).Path }

# webui\run.ps1 -> repository root
$RepoRoot = Split-Path -Parent $ScriptDir
if ([string]::IsNullOrEmpty($RepoRoot)) { $RepoRoot = (Get-Location).Path }
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$LogDir = Join-Path $RepoRoot '.tmp'
$PidFile = Join-Path $LogDir 'webui.pid'

function Get-ListenerPid {
    param([int]$P)
    $conn = Get-NetTCPConnection -LocalPort $P -State Listen -ErrorAction SilentlyContinue
    if ($conn) { return [int]($conn | Select-Object -First 1).OwningProcess }
    return 0
}

function Show-Status {
    $procId = Get-ListenerPid -P $Port
    if ($procId -eq 0) {
        Write-Host ("[status] port {0}: NOT listening" -f $Port) -ForegroundColor Yellow
    } else {
        $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
        Write-Host ("[status] port {0}: listening, PID {1} ({2})" -f $Port, $procId, $proc.ProcessName) -ForegroundColor Green
    }
    try {
        $r = Invoke-WebRequest -Uri ("http://127.0.0.1:{0}" -f $Port) -UseBasicParsing -TimeoutSec 5
        Write-Host ("[status] HTTP {0}, {1} bytes" -f $r.StatusCode, $r.Content.Length) -ForegroundColor Green
    } catch {
        Write-Host ("[status] HTTP probe failed: {0}" -f $_.Exception.Message) -ForegroundColor Yellow
    }
    # Prefer the normal log; the .err.log is written on every startup because NiceGUI emits
    # config warnings to stderr, so "newest file" alone would always pick the noisy one.
    $lastLog = Get-ChildItem -Path $LogDir -Filter 'webui-*.log' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notlike '*.err.log' } |
        Sort-Object LastWriteTime | Select-Object -Last 1
    if (-not $lastLog) {
        $lastLog = Get-ChildItem -Path $LogDir -Filter 'webui-*.err.log' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime | Select-Object -Last 1
    }
    if ($lastLog) {
        Write-Host ("[status] log: {0}" -f $lastLog.FullName)
        Get-Content $lastLog.FullName -Tail 5 -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host ("         {0}" -f $_)
        }
    }
}

function Stop-Server {
    $procId = Get-ListenerPid -P $Port
    if ($procId -eq 0) {
        Write-Host ("[stop] nothing listening on port {0}" -f $Port) -ForegroundColor Yellow
    } else {
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 800
        Write-Host ("[stop] stopped PID {0}" -f $procId) -ForegroundColor Green
    }
    if (Test-Path $PidFile) { Remove-Item $PidFile -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path $Python)) {
    Write-Host ("[error] python not found: {0}" -f $Python) -ForegroundColor Red
    Write-Host "        create the venv first: python -m venv .venv && .\.venv\Scripts\pip install -e ." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Force -Path $LogDir | Out-Null }

if ($Status) { Show-Status; exit 0 }
if ($Stop) { Stop-Server; exit 0 }
if ($Restart) { Stop-Server; $Background = $true }

if ($Background) {
    $busy = Get-ListenerPid -P $Port
    if ($busy -ne 0) {
        Write-Host ("[start] port {0} already in use by PID {1}; use -Restart to replace it" -f $Port, $busy) -ForegroundColor Yellow
        exit 1
    }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $log = Join-Path $LogDir ("webui-{0}.log" -f $stamp)
    $args = @('-m', 'webui.app')
    $p = Start-Process -FilePath $Python -ArgumentList $args -WorkingDirectory $RepoRoot `
        -RedirectStandardOutput $log -RedirectStandardError (Join-Path $LogDir ("webui-{0}.err.log" -f $stamp)) `
        -WindowStyle Hidden -PassThru
    Set-Content -Path $PidFile -Value $p.Id -Encoding ascii
    # wait for the port to come up (max ~20s)
    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if ((Get-ListenerPid -P $Port) -ne 0) { $ready = $true; break }
    }
    if ($ready) {
        Write-Host ("[start] PID {0} listening on http://localhost:{1}" -f $p.Id, $Port) -ForegroundColor Green
        Write-Host ("[start] log: {0}" -f $log)
        if ($Open) { Start-Process ("http://localhost:{0}" -f $Port) }
    } else {
        Write-Host ("[start] did NOT come up in 20s; see {0}" -f $log) -ForegroundColor Red
        Get-Content $log -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host ("        {0}" -f $_) }
        exit 1
    }
    exit 0
}

# foreground
$busy = Get-ListenerPid -P $Port
if ($busy -ne 0) {
    Write-Host ("[start] port {0} already in use by PID {1}; stop it first (-Stop)" -f $Port, $busy) -ForegroundColor Yellow
    exit 1
}
Write-Host ("[start] foreground on http://localhost:{0}  (Ctrl+C to stop)" -f $Port) -ForegroundColor Green
Push-Location $RepoRoot
try {
    & $Python -m webui.app
} finally {
    Pop-Location
}
