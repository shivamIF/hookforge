@echo off
REM HookForge - start the private workspace on this computer (http://localhost:8765).
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo HookForge is not set up yet. Running setup_windows.bat first ...
  call setup_windows.bat || exit /b 1
)

set "PORT=%~1"
if "%PORT%"=="" set "PORT=8765"

echo Starting HookForge on http://localhost:%PORT%  (close this window or press Ctrl+C to stop)
start "" "http://localhost:%PORT%"
".venv\Scripts\python.exe" -m uvicorn app.server:app --host 127.0.0.1 --port %PORT%
pause
