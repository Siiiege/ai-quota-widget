@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if %errorlevel%==0 (
  echo [1/2] Creating .venv with uv...
  uv venv .venv || goto :err
  echo [2/2] Installing dependencies...
  uv pip install --python .venv\Scripts\python.exe -r requirements.txt || goto :err
) else (
  echo [1/2] Creating .venv with python...
  python -m venv .venv || goto :err
  echo [2/2] Installing dependencies...
  .venv\Scripts\pip.exe install -r requirements.txt || goto :err
)

echo.
echo Done! Double-click launch.vbs to start AI Quota Widget.
pause
exit /b 0

:err
echo.
echo Setup failed. Please make sure 64-bit Python 3.10+ (or uv) is installed.
pause
exit /b 1
