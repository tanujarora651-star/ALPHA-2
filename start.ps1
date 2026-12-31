# Windows: right-click > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File start.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Host.UI.RawUI.WindowTitle = "ALPHA 2 (keep this window open)"
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw "Install Python 3.13 from python.org first" }
if (-not (Test-Path .venv)) { python -m venv .venv }
& .venv\Scripts\python -m pip install -q -r backend\requirements.txt
if ($LASTEXITCODE) { throw "Python packages failed to install" }
if (-not (Test-Path frontend\out)) {
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "The finished app in frontend\out is missing. Restore it with: git checkout -- frontend/out" }
  Push-Location frontend; npm ci --no-audit --no-fund; npm run build; Pop-Location
}
if (-not $env:ALPHA2_NO_BROWSER) { Start-Process "http://localhost:8420" }
Write-Host "`n  ALPHA 2 runs in this window. Closing it stops the bot. You can minimise it.`n"
Set-Location backend
& ..\.venv\Scripts\python -m alpha2 @args
