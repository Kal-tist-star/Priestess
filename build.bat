@echo off
:: 普瑞赛斯 构建入口（2026-10-24 起改为转调 scripts\build.py）
::
:: 为什么不再自己干：老版本第 3 步把 data\chats.db 与 config\settings.json
:: copy 进 dist —— 前者是真实聊天记录（实测 926 条消息），后者含 API 密钥。
:: 于是"把 exe 拷给朋友试试"就等于把私聊一起发出去。而且它用 copy /Y 备份，
:: WAL 模式下会丢尾部数据（实测 1149 → 1144 条）。
::
:: 现在真正的逻辑全在 scripts\build.py：默认打干净包（空库 + 脱敏配置），
:: 要打自用包显式加 --with-user-data，构建完还会自检"包里不许有真实消息/密钥"。
::
:: 用法：
::   build.bat                  干净包（发给别人用这个）
::   build.bat --with-user-data 自用包（含你的聊天记录，别外传）
::   build.bat --skip-models    不复制大模型（迭代时快）
::   build.bat --clean          先删 build/ 与 dist/
::   build.bat --dry-run        只打印计划

cd /d "%~dp0"
setlocal

where python >nul 2>nul
if errorlevel 1 (
    echo    FAIL 找不到 python —— 请先装 Python 3.12 并加进 PATH
    pause
    exit /b 1
)

python scripts\build.py %*
set RC=%errorlevel%

echo.
if %RC% equ 0 (
    echo   EXE: dist\Puresis\Puresis.exe
) else if %RC% equ 2 (
    echo   !! 构建出来了，但自检不通过 —— 别发这个包，先看上面的问题清单
) else (
    echo   !! 构建失败（退出码 %RC%）
)
pause
exit /b %RC%
