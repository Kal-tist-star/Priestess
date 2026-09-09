@echo off
:: 普瑞赛斯 构建脚本 — 自动备份/恢复用户数据 + 复制模型资源
cd /d "%~dp0"

echo ========================================
echo   普瑞赛斯 Build Script
echo ========================================
echo.

:: ── 1. 备份用户数据 ──
echo [1/5] 备份用户数据...
if exist "data\chats.db" (
    mkdir "data\backups" 2>nul
    copy /Y "data\chats.db" "data\backups\chats.db" >nul
    echo    OK 已备份 chats.db
)
if exist "config\settings.json" (
    copy /Y "config\settings.json" "data\backups\settings.json" >nul
    echo    OK 已备份 settings.json
)

:: ── 2. 构建 EXE ──
echo.
echo [2/5] 运行 PyInstaller...
pyinstaller Puresis.spec --noconfirm
if %errorlevel% neq 0 (
    echo    FAIL 构建失败！
    pause
    exit /b 1
)
echo    OK 构建完成

:: ── 3. 恢复用户数据 ──
echo.
echo [3/5] 恢复用户数据到 dist...
if not exist "dist\Puresis\data\memories" mkdir "dist\Puresis\data\memories"
if not exist "dist\Puresis\config"      mkdir "dist\Puresis\config"

if exist "data\chats.db" (
    copy /Y "data\chats.db" "dist\Puresis\data\chats.db" >nul
    echo    OK 已恢复 chats.db
)
if exist "config\settings.json" (
    copy /Y "config\settings.json" "dist\Puresis\config\settings.json" >nul
    echo    OK 已恢复 settings.json
)
if exist "data\memories" (
    xcopy /E /Y "data\memories\*" "dist\Puresis\data\memories\" >nul 2>&1
    echo    OK 已恢复 memories
)

:: ── 4. 复制模型资源和运行时依赖 ──
echo.
echo [4/5] 复制模型资源...

:: VOSK 离线语音识别模型（~42MB）
if exist "data\vosk-model-small-cn-0.22" (
    if not exist "dist\Puresis\data\vosk-model-small-cn-0.22" mkdir "dist\Puresis\data\vosk-model-small-cn-0.22"
    robocopy "data\vosk-model-small-cn-0.22" "dist\Puresis\data\vosk-model-small-cn-0.22" /E /NFL /NDL /NJH /NJS >nul
    echo    OK VOSK 模型
) else (
    echo    -- VOSK 模型未找到（跳过）
)

:: Whisper 高精度语音识别模型（~466MB）
if exist "data\faster-whisper-small" (
    if not exist "dist\Puresis\data\faster-whisper-small" mkdir "dist\Puresis\data\faster-whisper-small"
    robocopy "data\faster-whisper-small" "dist\Puresis\data\faster-whisper-small" /E /NFL /NDL /NJH /NJS >nul
    echo    OK Whisper small 模型
) else (
    echo    -- Whisper small 模型未找到（跳过）
)

:: Whisper large-v3 高精度语音识别模型（~3GB，GPU 用户推荐）
if exist "data\faster-whisper-large-v3" (
    if not exist "dist\Puresis\data\faster-whisper-large-v3" mkdir "dist\Puresis\data\faster-whisper-large-v3"
    robocopy "data\faster-whisper-large-v3" "dist\Puresis\data\faster-whisper-large-v3" /E /NFL /NDL /NJH /NJS >nul
    echo    OK Whisper large-v3 模型
) else (
    echo    -- Whisper large-v3 模型未找到（首次启动时自动下载）
)

:: Tesseract OCR 引擎
if exist "tesseract" (
    robocopy "tesseract" "dist\Puresis\tesseract" /E /NFL /NDL /NJH /NJS >nul
    echo    OK Tesseract OCR
) else (
    echo    -- Tesseract 未找到（跳过，游戏 OCR 不可用）
)

:: 参考音频（GPT-SoVITS 语音克隆用）
if exist "data\reference_audio" (
    robocopy "data\reference_audio" "dist\Puresis\data\reference_audio" /E /NFL /NDL /NJH /NJS >nul
    echo    OK 参考音频
) else (
    echo    -- 参考音频未找到（跳过）
)

:: RVC 银狼音色模型
if exist "data\models\sw_model.pth" (
    copy /Y "data\models\sw_model.pth" "dist\Puresis\data\models\sw_model.pth" >nul
    echo    OK sw_model.pth
)
if exist "data\models\sw_index.index" (
    copy /Y "data\models\sw_index.index" "dist\Puresis\data\models\sw_index.index" >nul
    echo    OK sw_index.index
)

:: RVC 转换脚本
if exist "scripts" (
    if not exist "dist\Puresis\scripts" mkdir "dist\Puresis\scripts"
    robocopy "scripts" "dist\Puresis\scripts" /E /NFL /NDL /NJH /NJS >nul
    echo    OK scripts
)

:: ffmpeg（RVC 音色转换需要，214MB）
if not exist "dist\Puresis\_internal\ffmpeg.exe" (
    for %%p in (
        "F:\ffmpeg-8.1-full_build\bin\ffmpeg.exe"
        "C:\ffmpeg\bin\ffmpeg.exe"
        "ffmpeg.exe"
    ) do (
        if exist %%p (
            copy /Y %%p "dist\Puresis\_internal\ffmpeg.exe" >nul
            echo    OK ffmpeg
            goto :ffmpeg_done
        )
    )
    echo    -- ffmpeg 未找到（跳过，银狼音色效果不可用）
    echo    提示：从 https://www.gyan.dev/ffmpeg/builds/ 下载 essentials 版本
    echo    并将 ffmpeg.exe 放入 dist\Puresis\_internal\
)
:ffmpeg_done

:: ── 5. 验证 ──
echo.
echo [5/5] 验证...
python -c "import sqlite3; db=sqlite3.connect('dist/Puresis/data/chats.db'); c=db.cursor(); c.execute('SELECT COUNT(*) FROM messages'); print(f'   DB messages: {c.fetchone()[0]}'); c.execute('SELECT COUNT(*) FROM sessions'); print(f'   DB sessions: {c.fetchone()[0]}')" 2>nul
if errorlevel 1 (
    echo    -- 数据库验证跳过（可能是首次构建）
)

echo.
echo ========================================
echo   构建完成！
echo   EXE: dist\Puresis\Puresis.exe
echo ========================================
echo.
echo 注意：GPT-SoVITS 语音克隆需要 third_party\GPT-SoVITS 目录。
echo 如果不需要此功能，可以忽略；否则请手动复制：
echo   xcopy /E /Y "third_party\GPT-SoVITS" "dist\Puresis\third_party\GPT-SoVITS\"
pause
