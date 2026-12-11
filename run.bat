@echo off
REM myAISky: run backend.main:app with uvicorn from the project root, then open the browser
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
) else (
    set "PY=python"
)

set "URL=http://127.0.0.1:8000"

REM Open the browser once the server answers (polls up to ~30s)
start "" /b powershell -NoProfile -Command "for ($i=0; $i -lt 60; $i++) { try { Invoke-WebRequest '%URL%/api/logs' -UseBasicParsing -TimeoutSec 1 | Out-Null; Start-Process '%URL%'; break } catch { Start-Sleep -Milliseconds 500 } }"

echo [myAISky] %URL%  (Ctrl+C to stop)
"%PY%" -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
pause
