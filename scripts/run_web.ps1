[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  BIOCORE — TRO LY RAG SINH HOC SGK 6-12 (FASTAPI + WEB)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

$VenvPy = Join-Path $Root "venv\Scripts\python.exe"
$VenvUvicorn = Join-Path $Root "venv\Scripts\uvicorn.exe"

function Test-EnvOk {
    if (-not (Test-Path $VenvPy) -or -not (Test-Path $VenvUvicorn)) { return $false }
    & $VenvPy -c "import importlib.util, sys; pkgs=['fastapi','uvicorn','chromadb','google.genai','dotenv','pydantic']; sys.exit(0 if all(importlib.util.find_spec(p) for p in pkgs) else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
}

if (-not (Test-EnvOk)) {
    Write-Host "-> Dang thiet lap moi truong Python & cai dat thu vien (lan dau)..." -ForegroundColor Yellow
    if (Test-Path (Join-Path $Root "venv")) {
        Remove-Item -Recurse -Force (Join-Path $Root "venv") -ErrorAction SilentlyContinue
    }
    $pyCmd = $null
    foreach ($c in @("py -3.12", "py -3.11", "py -3.10", "python")) {
        $parts = $c.Split(" ")
        if (Get-Command $parts[0] -ErrorAction SilentlyContinue) {
            $pyCmd = $parts
            break
        }
    }
    if (-not $pyCmd) {
        Write-Host "[LOI] Khong tim thay Python. Vui long cai Python 3.11/3.12 roi chay lai." -ForegroundColor Red
        exit 1
    }
    $exe = $pyCmd[0]
    $argsPre = if ($pyCmd.Length -gt 1) { $pyCmd[1..($pyCmd.Length-1)] } else { @() }
    & $exe @argsPre -m venv (Join-Path $Root "venv")
    & $VenvPy -m pip install --upgrade pip
    & $VenvPy -m pip install -r (Join-Path $Root "requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[LOI] Cai dat thu vien that bai." -ForegroundColor Red
        exit 1
    }
}

$portBusy = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($portBusy) {
    Write-Host "[Thong bao] Web BioCore da dang chay san tai http://localhost:8000" -ForegroundColor Green
    Start-Process "http://localhost:8000"
    Start-Sleep -Seconds 2
    exit 0
}

Write-Host "[OK] Dang khoi dong Backend FastAPI tai: http://localhost:8000" -ForegroundColor Green
Write-Host "     (Tai lieu API Swagger: http://localhost:8000/docs)" -ForegroundColor Gray
Write-Host "     Giu cua so nay mo trong khi su dung trang Web." -ForegroundColor Gray
Write-Host ""

Start-Job -ScriptBlock {
    Start-Sleep -Seconds 2
    Start-Process "http://localhost:8000"
} | Out-Null

& $VenvUvicorn server:app --host 127.0.0.1 --port 8000
