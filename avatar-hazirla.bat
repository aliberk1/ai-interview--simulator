@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Once baslat.bat ile kurulumu tamamlayin.
    pause
    exit /b 1
)
if exist "frontend\interviewer.png" (
    echo Gorsel zaten hazir.
    pause
    exit /b 0
)
choice /C EH /N /M "ElevenLabs ile bir ucretli avatar gorseli olusturulsun mu? [E/H] "
if not "%errorlevel%"=="1" exit /b 0
".venv\Scripts\python.exe" -m services.elevenlabs_avatar
set "result=%errorlevel%"
pause
exit /b %result%
