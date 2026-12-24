@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PORT=8011"
set "URL=http://127.0.0.1:%PORT%"
set "PYTHON_EXE=.venv\Scripts\python.exe"

curl.exe -fsS --max-time 3 "%URL%/health" 2>nul | findstr /c:"pgvector_enabled" >nul
if not errorlevel 1 (
    echo Uygulama zaten calisiyor. %URL%
    start "" "%URL%"
    exit /b 0
)

if not exist ".env" (
    copy /-y ".env.example" ".env" >nul || goto hata
)
if not exist "%PYTHON_EXE%" (
    echo Python ortami kuruluyor...
    python -m venv .venv || goto hata
    "%PYTHON_EXE%" -m pip install -r requirements.txt || goto hata
)

echo PostgreSQL hazirlaniyor...
docker info >nul 2>&1
if errorlevel 1 (
    echo Docker Desktop baslatiliyor...
    docker desktop start --timeout 120 || goto hata
)
docker compose up -d --wait --wait-timeout 60 postgres || goto hata

echo Adres: %URL%
echo Sunucuyu durdurmak icin bu pencerede Ctrl+C tuslarina basin.
start "" /b powershell.exe -NoProfile -Command "for ($i = 0; $i -lt 60; $i++) { try { $h = Invoke-RestMethod '%URL%/health' -TimeoutSec 2; if ($h.providers.avatar) { Start-Process '%URL%'; break } } catch {} ; Start-Sleep -Seconds 1 }"
"%PYTHON_EXE%" -m uvicorn main:app --host 127.0.0.1 --port %PORT%
if errorlevel 1 goto hata
exit /b 0

:hata
echo Baslatma basarisiz. Yukaridaki hata mesajini kontrol edin.
pause
exit /b 1
