$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  throw "Missing .venv. Run setup.bat first."
}

& $py -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --windowed `
  --name "AI-Quota-Widget" `
  --add-data "ui;ui" `
  --collect-all webview `
  --hidden-import clr_loader `
  --hidden-import pythonnet `
  app.py

Write-Host "Build complete: dist\AI-Quota-Widget.exe" -ForegroundColor Green
