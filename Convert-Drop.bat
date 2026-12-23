@echo off
chcp 65001 >nul
title MediaKit - Convert to MP3 / WAV
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found on PATH. Install Python 3 and try again.
    pause
    exit /b 1
)
python "%~dp0convert.py" %*
echo.
pause
