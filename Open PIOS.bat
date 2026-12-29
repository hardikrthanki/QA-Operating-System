@echo off
setlocal
cd /d "%~dp0"
echo Starting PIOS...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1"
if errorlevel 1 (
  echo.
  echo PIOS could not start. Review runtime_data\logs and try again.
  pause
  exit /b 1
)
start "" "http://localhost:5173"
endlocal
