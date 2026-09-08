# One-command local startup (Windows PowerShell)
#   .\run.ps1            → demo data + API + frontend
#   .\run.ps1 -Live      → live FIRMS pull instead of demo
#   .\run.ps1 -NoSeed    → skip the ingestion step (use existing DB)
param([switch]$Live, [switch]$NoSeed)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

Write-Host "== backend deps ==" -ForegroundColor Cyan
Push-Location "$root\backend"
if (-not (Test-Path venv)) { python -m venv venv }
& .\venv\Scripts\python.exe -m pip install -q -r requirements.txt

if (-not $NoSeed) {
    Write-Host "== ingesting ($(if($Live){'LIVE'}else{'DEMO'})) ==" -ForegroundColor Cyan
    $mode = if ($Live) { @() } else { @("--demo") }
    & .\venv\Scripts\python.exe -m pipeline.run @mode
}

Write-Host "== starting API on :8000 ==" -ForegroundColor Cyan
Start-Process -WindowStyle Minimized powershell -ArgumentList `
    "-NoExit","-Command","cd '$root\backend'; .\venv\Scripts\uvicorn.exe main:app --host 0.0.0.0 --port 8000"
Pop-Location

Write-Host "== starting frontend on :5173 ==" -ForegroundColor Cyan
Push-Location "$root\frontend"
if (-not (Test-Path node_modules)) { npm install }
Start-Process -WindowStyle Minimized powershell -ArgumentList `
    "-NoExit","-Command","cd '$root\frontend'; npm run dev"
Pop-Location

Start-Sleep 3
Write-Host "`nAPI  → http://localhost:8000/docs" -ForegroundColor Green
Write-Host "App  → http://localhost:5173" -ForegroundColor Green
