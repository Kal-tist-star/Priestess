@echo off
cd /d "%~dp0"

rem ══ 视觉语言 v2 (2026-11-01): 源码优先 ══
rem dist\Puresis\Puresis.exe 是 10-29 的旧包(不含墨空/纸窗新 UI)。
rem 日常双击 = 源码版; 要更新打包版本请跑 build.bat。
rem 语音引擎(银狼=GPT-SoVITS / 其他=CosyVoice)需要时另点对应的 启动语音-*.bat。

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw main.py
    exit /b
)

if exist "C:\Program Files\Python312\pythonw.exe" (
    start "" "C:\Program Files\Python312\pythonw.exe" main.py
    exit /b
)

where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
    exit /b
)

echo [提示] 未找到 Python, 回落打包版本 dist\Puresis\Puresis.exe
echo        注意: 该打包版本可能不含最新界面改动, 建议先跑 build.bat 更新
if exist "dist\Puresis\Puresis.exe" (
    start "" "dist\Puresis\Puresis.exe"
    exit /b
)

echo [错误] 未找到 Python, 也无法找到打包版本 dist\Puresis\Puresis.exe
echo 请先安装 Python 3.8+ 并 pip install -r requirements.txt
pause
