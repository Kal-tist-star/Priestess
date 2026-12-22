@echo off
cd /d "%~dp0"
py -3.12 -m venv .venv-v2
if errorlevel 1 (
  echo Please install Python 3.12 or use python -m venv .venv-v2.
  pause
  exit /b 1
)
".venv-v2\Scripts\python.exe" -m pip install -r requirements-v2.txt
pause
