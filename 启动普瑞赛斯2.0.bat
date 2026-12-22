@echo off
cd /d "%~dp0"
if exist ".venv-v2\Scripts\python.exe" (
  ".venv-v2\Scripts\python.exe" run_v2.py
  if errorlevel 1 pause
  exit /b
)
echo Please run Install 2.0 dependencies first.
pause
