@echo off
chcp 65001 >nul
setlocal
rem ===================================================================
rem  把 241 帧/动作的完整抽帧搬进仓库 assets\pet\dafeiyu
rem
rem  为什么需要手动跑一次：全量抽帧落在 D:\AI\pet_frames（约 1.7GB），
rem  而 DSH 的脚本进程是低完整性级别，写不进 D:\普瑞塞斯。这个脚本用你自己的
rem  账户跑（双击就行），一次搬完，之后普瑞塞斯不再依赖任何环境变量。
rem
rem  搬完的效果：每个动作从 32 帧变 241 帧，按 24fps 播正好 10.04 秒 ——
rem  和 dsh-pet 原版一致（原来只播 1.33 秒，快 7.5 倍）。
rem ===================================================================

set SRC=D:\AI\pet_frames
set DST=%~dp0..\assets\pet\dafeiyu

if not exist "%SRC%" (
    echo [x] 找不到抽帧目录 %SRC%
    pause
    exit /b 1
)

echo 源 : %SRC%
echo 目标: %DST%
echo 开始复制（约 1.7GB，几分钟）...
echo.

robocopy "%SRC%" "%DST%" /E /R:1 /W:1 /NFL /NDL /NJH /NP
set RC=%ERRORLEVEL%

if %RC% GEQ 8 (
    echo.
    echo [x] 复制失败，robocopy 返回 %RC%
    pause
    exit /b 1
)

echo.
echo [ok] 完成。校验：Relax 目录应有 241 帧
dir /b "%DST%\Relax\frame_*.png" | find /c "frame_" 
echo 现在重启普瑞塞斯即可。
pause
