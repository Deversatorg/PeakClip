@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Peakclip MVP 3.0

echo ============================================================
echo                    PEAKCLIP  MVP 3.0
echo ============================================================
echo.
set /p url="Paste Twitch VOD link and press Enter: "

if "%url%"=="" (
    echo No link entered. Exiting.
    pause
    exit /b
)

echo.
echo Burn subtitles into the video?
echo   y = subtitles visible on the clip (slower, best for shorts)
echo   n = separate .srt file only
set /p subs="Your choice (Enter = yes): "

set FLAGS=--burn-subs
if /i "%subs%"=="n" set FLAGS=

echo.
echo Note: the first run downloads the speech model (~150 MB). Please wait.
echo.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run.py "%url%" %FLAGS%
) else (
    py run.py "%url%" %FLAGS%
)

echo.
echo ============================================================
echo  Finished. Clips are in this folder. You can close window.
echo ============================================================
pause
