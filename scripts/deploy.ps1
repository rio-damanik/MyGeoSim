<#
.SYNOPSIS
    MyGeoSim -- gated deploy. Runs the quality gate first, then releases.

.DESCRIPTION
    One command, idempotent, fail-closed. Every gate must pass before anything
    leaves the machine; the first failure stops the run with a non-zero exit
    code, which makes it safe to call from CI.

    Gates
      1. Python deps importable (flask, device.py)
      2. test_device.py            -- end-to-end device tests on the fake iPhone
      3. Boot app.py, smoke /api/health + / + /api/devices, then shut it down

    Release targets
      -Target local   (default)  nothing is deployed; the gate output is the proof
      -Target vercel             git commit + push, then `vercel deploy --prod`
      -Target both               gate + vercel

.PARAMETER Target
    local | vercel | both.

.PARAMETER SkipTests
    Hotfix escape hatch: run only the import gate and the health smoke test.

.PARAMETER Message
    Commit message for the vercel target (default: release with timestamp).

.PARAMETER NoPush
    Commit locally but do not push / deploy. Useful for a dry run.

.PARAMETER NoSync
    Skip `pip install -r requirements.txt`.

.PARAMETER Port
    Port used for the temporary smoke-test server (default 5099).

.PARAMETER WhatIf
    Print the plan and the quality gate, but make no changes at all -- no pip
    install, no git commit, no deploy.

.EXAMPLE
    .\scripts\deploy.ps1
    Sync deps, run the gate. Target 'local' does not deploy.

.EXAMPLE
    .\scripts\deploy.ps1 -Target vercel -Message "ui: glass sidebar"

.EXAMPLE
    .\scripts\deploy.ps1 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet("local", "vercel", "both")]
    [string]$Target = "local",
    [switch]$SkipTests,
    [switch]$NoSync,
    [string]$Message = "",
    [switch]$NoPush,
    [int]$Port = 5099
)

$dryRun = [bool]$WhatIfPreference
# -WhatIf is a switch we honour ourselves; leaving it set would make every
# cmdlet in this script (Stop-Process included) skip its work.
$WhatIfPreference = $false

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$script:Failed = $false
function Step($name) { Write-Host ""; Write-Host "==> $name" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "    [ ok ] $msg" -ForegroundColor Green }
function Fail($msg) { Write-Host "    [FAIL] $msg" -ForegroundColor Red; $script:Failed = $true }

# ---------------------------------------------------------------------------
# Interpreter
# ---------------------------------------------------------------------------
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $python) { Write-Host "No Python interpreter found (.venv\Scripts\python.exe or python on PATH)." -ForegroundColor Red; exit 1 }
Ok "interpreter: $python"

# ---------------------------------------------------------------------------
# Setup -- dependencies
# ---------------------------------------------------------------------------
if ($NoSync) {
    Step "Setup  dependencies (SKIPPED)"
    Write-Host "    -NoSync was passed" -ForegroundColor Yellow
}
elseif ($dryRun) {
    Step "Setup  dependencies (WhatIf)"
    Write-Host "    would run: $python -m pip install -r requirements.txt" -ForegroundColor Yellow
}
else {
    Step "Setup  dependencies"
    & $python -m pip install -r requirements.txt --quiet --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { Fail "pip install -r requirements.txt failed"; exit 1 }
    Ok "requirements.txt satisfied"
}

# ---------------------------------------------------------------------------
# Gate 1 -- imports
# ---------------------------------------------------------------------------
Step "Gate 1/3  imports"
& $python -c "import flask, app, device; print('version', app.APP_VERSION, '| device support', device.PYMOBILEDEVICE_AVAILABLE)"
if ($LASTEXITCODE -ne 0) { Fail "flask / app.py / device.py failed to import"; exit 1 }
Ok "app.py and device.py import"

# ---------------------------------------------------------------------------
# Gate 2 -- device tests
# ---------------------------------------------------------------------------
if ($SkipTests) {
    Step "Gate 2/3  device tests (SKIPPED)"
    Write-Host "    -SkipTests was passed" -ForegroundColor Yellow
}
else {
    Step "Gate 2/3  device tests (test_device.py)"
    & $python test_device.py
    if ($LASTEXITCODE -ne 0) { Fail "test_device.py reported failures"; exit 1 }
    Ok "all device checks passed"
}

# ---------------------------------------------------------------------------
# Gate 3 -- live smoke test of the real server
# ---------------------------------------------------------------------------
Step "Gate 3/3  live smoke test on port $Port"
$env:MYGEOSIM_PORT = "$Port"
$env:MYGEOSIM_HOST = "127.0.0.1"

# A previous run may have left the port busy; starting a second server would
# only reproduce a stale answer, so fail early with a clear message.
$stale = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($stale) {
    Fail "port $Port is already in use (PID $($stale[0].OwningProcess)) - stop it or pass -Port"
    exit 1
}

$proc = Start-Process -FilePath $python -ArgumentList "app.py" -PassThru -NoNewWindow `
    -RedirectStandardOutput "$env:TEMP\mygeosim-deploy.out" -RedirectStandardError "$env:TEMP\mygeosim-deploy.err"

try {
    $base = "http://127.0.0.1:$Port"
    $health = $null
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $health = Invoke-RestMethod "$base/api/health" -TimeoutSec 3
            if ($health.success) { break }
        }
        catch { }
    }
    if (-not $health -or -not $health.success) {
        Fail "GET /api/health did not answer"
        Get-Content "$env:TEMP\mygeosim-deploy.err" -ErrorAction SilentlyContinue | Select-Object -Last 20
        exit 1
    }
    Ok "health: service=$($health.service) version=$($health.version)"

    $page = Invoke-WebRequest "$base/" -UseBasicParsing -TimeoutSec 10
    if ($page.StatusCode -eq 200 -and $page.Content -match "MyGeoSim") { Ok "index renders (HTTP 200)" } else { Fail "index did not render" }

    # /api/devices must answer JSON whether or not a phone is plugged in.
    $devices = Invoke-RestMethod "$base/api/devices" -TimeoutSec 15
    Ok "/api/devices answers (success=$($devices.success), count=$(@($devices.devices).Count))"
}
finally {
    if ($proc -and -not $proc.HasExited) {
        # The Flask dev server with threaded=True is the only process here, so
        # killing the PID we started is enough; verify the port actually freed.
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        $proc.WaitForExit(5000) | Out-Null
    }
    for ($i = 0; $i -lt 10; $i++) {
        if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 300
    }
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "    [warn] port $Port still listening after shutdown" -ForegroundColor Yellow
    }
}

if ($script:Failed) { Write-Host ""; Write-Host "DEPLOY BLOCKED: quality gate failed." -ForegroundColor Red; exit 1 }
Write-Host ""
Write-Host "QUALITY GATE: PASSED" -ForegroundColor Green

# ---------------------------------------------------------------------------
# Release -- local
# ---------------------------------------------------------------------------
if ($dryRun) {
    Write-Host ""
    Write-Host "-WhatIf: gate passed, nothing released (target '$Target')." -ForegroundColor Yellow
    if ($Target -ne "local") {
        Write-Host "    would commit/push and run: vercel deploy --prod" -ForegroundColor Yellow
    }
    exit 0
}

if ($Target -eq "local") {
    Write-Host ""
    Write-Host "Target 'local': nothing deployed. Start the app with:" -ForegroundColor Gray
    Write-Host "    .\.venv\Scripts\python.exe app.py    # http://127.0.0.1:5000" -ForegroundColor Gray
    Write-Host "iPhone guide: docs\panduan-iphone.html" -ForegroundColor Gray
    exit 0
}

# ---------------------------------------------------------------------------
# Release -- vercel
# ---------------------------------------------------------------------------
Step "Release  git"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git not found"; exit 1 }
if (-not (Get-Command vercel -ErrorAction SilentlyContinue)) { Fail "vercel CLI not found (npm i -g vercel)"; exit 1 }

$dirty = git status --porcelain
if ($dirty) {
    if (-not $Message) { $Message = "release: QC passed $(Get-Date -Format 'yyyy-MM-dd HH:mm')" }
    git add -A
    if ($LASTEXITCODE -ne 0) { Fail "git add failed"; exit 1 }
    git commit -m $Message
    if ($LASTEXITCODE -ne 0) { Fail "git commit failed"; exit 1 }
    Ok "committed: $Message"
}
else {
    Ok "working tree clean, nothing to commit"
}

if ($NoPush) {
    Write-Host ""
    Write-Host "-NoPush: stopping before push/deploy." -ForegroundColor Yellow
    exit 0
}

git push origin HEAD
if ($LASTEXITCODE -ne 0) { Fail "git push failed"; exit 1 }
Ok "pushed to origin"

Step "Release  vercel deploy --prod"
$deployLog = & vercel deploy --prod --yes 2>&1
$deployLog | ForEach-Object { Write-Host "    $_" }
if ($LASTEXITCODE -ne 0) { Fail "vercel deploy failed"; exit 1 }

$url = ($deployLog | Select-String -Pattern '^https://\S+\.vercel\.app' | Select-Object -Last 1).Matches.Value
if (-not $url) { $url = "https://mygeosim.vercel.app" }
Ok "deployed: $url"

Step "Release  production smoke test"
for ($i = 0; $i -lt 20; $i++) {
    try {
        $h = Invoke-RestMethod "$url/api/health" -TimeoutSec 10
        if ($h.success) { Ok "prod health: version=$($h.version) device_support=$($h.device_support)"; break }
    }
    catch { Start-Sleep -Seconds 3 }
    if ($i -eq 19) { Fail "production /api/health never answered"; exit 1 }
}

Write-Host ""
Write-Host "RELEASED -> $url" -ForegroundColor Green
Write-Host "Reminder: cloud build has no USB, so iPhone control stays local (python app.py)." -ForegroundColor Gray
exit 0
