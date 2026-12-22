@echo off
chcp 65001 >nul
echo ============================================
echo  TrendFlow Sourcing Studio - Windows Launcher
echo ============================================
cd /d "%~dp0orchestrator"
if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating Python virtual environment...
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
)
echo [2/2] Starting TrendFlow Studio at http://127.0.0.1:8765 ...
.venv\Scripts\python run_server.py
pause
