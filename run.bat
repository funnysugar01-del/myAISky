@echo off
REM myAISky: run backend.main:app with uvicorn from the project root
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
) else (
    set "PY=python"
)

echo [myAISky] http://127.0.0.1:8000  (Ctrl+C to stop)
"%PY%" -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
pause
