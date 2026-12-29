param([string]$PythonPath = "$PSScriptRoot\.venv\Scripts\python.exe")

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = $PythonPath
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

if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
Write-Host "Build complete: dist\AI-Quota-Widget.exe" -ForegroundColor Green
