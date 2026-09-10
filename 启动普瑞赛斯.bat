@echo off
cd /d "%~dp0"

rem 优先使用打包版本, 否则用 Python 直接启动
if exist "dist\Puresis\Puresis.exe" (
    start "" "dist\Puresis\Puresis.exe"
    exit /b
)

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw main.py
    exit /b
)

where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
    exit /b
)

echo [错误] 未找到 Python, 也无法找到打包版本 dist\Puresis\Puresis.exe
echo 请先安装 Python 3.8+ 并 pip install -r requirements.txt
pause
