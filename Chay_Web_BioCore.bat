@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%~dp0scripts\run_web.ps1" (
    echo [LOI] Vui long giai nen thu muc truoc khi bam chay!
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run_web.ps1"
if %errorlevel% neq 0 (
    echo.
    pause
)
