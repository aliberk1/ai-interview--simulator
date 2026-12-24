@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Once baslat.bat ile kurulumu tamamlayin.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -c "import asyncio; from services.liveavatar_credits import report; asyncio.run(report())"
set "result=%errorlevel%"
pause
exit /b %result%
