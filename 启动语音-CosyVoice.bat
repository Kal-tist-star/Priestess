@echo off
chcp 65001 >nul
rem 其他角色(流萤/凯尔希/普瑞赛斯)语音引擎 (零样本克隆, 端口 9885)
cd /d "%~dp0third_party\CosyVoice"
if not exist "venv\Scripts\python.exe" (
    echo [错误] CosyVoice 环境不完整, 缺少 venv
    pause
    exit /b
)
venv\Scripts\python.exe cosyvoice_server.py
pause
