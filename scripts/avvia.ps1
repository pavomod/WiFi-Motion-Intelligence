# Wi-Fi Motion Intelligence - one-click start (Windows).
# First run: creates the Python virtualenv, installs dependencies, builds the frontend.
# Then starts the server on http://localhost:8000 and opens the browser.
#   -Rebuild   rebuild the frontend (after changing frontend code)
#   -Port N    HTTP port (default 8000)
param([switch]$Rebuild, [int]$Port = 8000)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$py = Join-Path $backend '.venv\Scripts\python.exe'

if (-not (Test-Path $py)) {
    Write-Host '[1/3] Creazione ambiente Python...' -ForegroundColor Cyan
    $sysPy = (Get-Command python -ErrorAction SilentlyContinue)
    if (-not $sysPy) { throw 'Python non trovato: installare Python 3.9+ da python.org (spuntare "Add to PATH").' }
    & python -m venv (Join-Path $backend '.venv')
    & $py -m pip install --upgrade pip -q
    & $py -m pip install -r (Join-Path $backend 'requirements.txt')
}

$dist = Join-Path $frontend 'dist\index.html'
if ($Rebuild -or -not (Test-Path $dist)) {
    Write-Host '[2/3] Compilazione interfaccia web...' -ForegroundColor Cyan
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'Node.js non trovato: installare Node 20+ da nodejs.org.' }
    Push-Location $frontend
    try {
        if (-not (Test-Path 'node_modules')) { npm install }
        npm run build
    } finally { Pop-Location }
}

Write-Host "[3/3] Avvio server su http://localhost:$Port (Ctrl+C per fermare)" -ForegroundColor Green
Start-Job -ScriptBlock { param($p) Start-Sleep 4; Start-Process "http://localhost:$p" } -ArgumentList $Port | Out-Null
Push-Location $backend
try { & $py -m uvicorn app.main:app --host 0.0.0.0 --port $Port } finally { Pop-Location }
