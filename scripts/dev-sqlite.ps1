# Local run without Postgres/Docker/Redis: SQLite API + worker + Vite console.
#   powershell -ExecutionPolicy Bypass -File scripts\dev-sqlite.ps1 [-Reset]
# Open http://localhost:5173 and sign in as any seeded user (tenant acme-insurance).
param([switch]$Reset)
$root = Split-Path $PSScriptRoot -Parent
$backend = Join-Path $root "backend"
$env:DOCKET_DATABASE_URL = "sqlite:///./docket-dev.db"
$env:DOCKET_AUTH_SECRET = "dev-secret-abcdefghijklmnopqrstu"
$env:DOCKET_PARTNER_SIM_API_TOKEN = "sim-token-abcdefghijklmnop12345"
$env:DOCKET_PARTNER_NORTHWIND_WEBHOOK_SECRET = "northwind-secret-abcdefghijklmnop"

Push-Location $backend
if ($Reset) { Remove-Item docket-dev.db* -ErrorAction SilentlyContinue }
uv run python -m docket.devdb
uv run python -m docket.seed
Start-Process -WindowStyle Minimized -FilePath uv -ArgumentList "run uvicorn --factory docket.main:create_app --port 8000"
Start-Process -WindowStyle Minimized -FilePath uv -ArgumentList "run python -m docket.worker"
Pop-Location

Push-Location (Join-Path $root "frontend")
if (-not (Test-Path node_modules)) { npm ci }
Start-Process -WindowStyle Minimized -FilePath npm.cmd -ArgumentList "run dev"
Pop-Location
Write-Host "API http://localhost:8000/docs   Console http://localhost:5173"
