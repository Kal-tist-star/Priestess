@echo off
chcp 65001 >nul
rem 银狼专属语音引擎 (few-shot 微调, 端口 9881)
set GPT_DIR=D:\普瑞塞斯\GPT-SoVITS-1007-cu124
if not exist "%GPT_DIR%\启动GPT-SoVITS服务.bat" (
    echo [错误] 未找到 %GPT_DIR%
    echo 请确认 GPT-SoVITS 目录位置后修改本脚本中的 GPT_DIR
    pause
    exit /b
)
start "" "%GPT_DIR%\启动GPT-SoVITS服务.bat"
