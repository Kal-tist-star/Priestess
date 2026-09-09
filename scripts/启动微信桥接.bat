@echo off
cd /d D:\普瑞塞斯\ai_chat_companion

REM 如果有有效的token，静默启动
"C:\Program Files\Python312\python.exe" -c "import json; from pathlib import Path; t=Path('data/ilink_token.json'); exit(0 if t.exists() else 1)" 2>nul
if %errorlevel% equ 0 (
    start "" /B "C:\Program Files\Python312\pythonw.exe" run_wechat_bot.py
) else (
    REM token过期，弹窗提醒扫码
    start "" "C:\Program Files\Python312\python.exe" run_wechat_bot.py
)
