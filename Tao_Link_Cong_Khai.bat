@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   TAO LINK CONG KHAI (HTTPS) CHO WEB BIOCORE (CONG 8000)
echo ============================================================
echo.

:: Kiem tra server FastAPI da chay tren cong 8000 chua
netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul 2>&1
if %errorlevel% neq 0 (
    echo [1/2] Dang tu dong bat Backend FastAPI tai cong 8000...
    start "BioCore Backend" cmd /c "call "%~dp0Chay_Web_BioCore.bat""
    timeout /t 4 >nul
)

if not exist "%~dp0tools\cloudflared.exe" (
    echo [Loi] Khong tim thay tools\cloudflared.exe. Dang tai lai...
    mkdir "%~dp0tools" 2>nul
    curl.exe -L -o "%~dp0tools\cloudflared.exe" "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)

echo [2/2] Dang tao duong link https://...trycloudflare.com ...
echo      (Copy link mau xanh duoi day gui cho ban be, giu cua so nay mo!)
echo.
"%~dp0tools\cloudflared.exe" tunnel --url http://127.0.0.1:8000
pause
