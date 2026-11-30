@echo off
chcp 65001 >nul
rem 银狼专属语音引擎 (few-shot 微调, 端口 9881)

rem 优先使用环境变量，否则使用相对路径
if defined GPT_SOVITS_DIR (
    set GPT_DIR=%GPT_SOVITS_DIR%
) else (
    set GPT_DIR=%~dp0..\GPT-SoVITS-1007-cu124
)

if not exist "%GPT_DIR%\启动GPT-SoVITS服务.bat" (
    echo [错误] 未找到 %GPT_DIR%
    echo 请设置环境变量 GPT_SOVITS_DIR 或确保相对路径正确
    pause
    exit /b
)
start "" "%GPT_DIR%\启动GPT-SoVITS服务.bat"
