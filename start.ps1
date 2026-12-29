<#
.SYNOPSIS
    Starts NovaKnowledge locally without Docker (migrations, public guide seed,
    FastAPI backend, and Vite frontend) in a single command.
#>

$ErrorActionPreference = 'Stop'

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RootDir 'backend'
$FrontendDir = Join-Path $RootDir 'frontend'
$PythonExe = Join-Path $BackendDir '.venv\Scripts\python.exe'
$AlembicExe = Join-Path $BackendDir '.venv\Scripts\alembic.exe'
$UvicornExe = Join-Path $BackendDir '.venv\Scripts\uvicorn.exe'

if (-not (Test-Path $PythonExe)) {
    Write-Error "Backend virtual environment not found at $PythonExe. Run setup in README.md first."
}
if (-not (Test-Path (Join-Path $FrontendDir 'node_modules'))) {
    Write-Error "Frontend dependencies not installed. Run 'npm ci' inside frontend/ first."
}

Write-Host '==> Running database migrations (alembic upgrade head)...' -ForegroundColor Cyan
Push-Location $BackendDir
try {
    & $AlembicExe upgrade head
    if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head failed with exit code $LASTEXITCODE" }

    Write-Host '==> Seeding public guide...' -ForegroundColor Cyan
    & $PythonExe -m app.services.public_guide
    if ($LASTEXITCODE -ne 0) { throw "public_guide seed failed with exit code $LASTEXITCODE" }
}
finally {
    Pop-Location
}

Write-Host '==> Starting FastAPI backend on http://127.0.0.1:8000 ...' -ForegroundColor Cyan
$BackendProcess = Start-Process `
    -FilePath $UvicornExe `
    -ArgumentList 'app.main:app', '--reload', '--host', '127.0.0.1', '--port', '8000' `
    -WorkingDirectory $BackendDir `
    -NoNewWindow `
    -PassThru

try {
    Write-Host '==> Starting Vite frontend on http://localhost:5173 (Ctrl+C to stop both)...' -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        npm run dev
    }
    finally {
        Pop-Location
    }
}
finally {
    if ($BackendProcess -and -not $BackendProcess.HasExited) {
        Write-Host '==> Stopping FastAPI backend...' -ForegroundColor Yellow
        Stop-Process -Id $BackendProcess.Id -Force -ErrorAction SilentlyContinue
    }
}
