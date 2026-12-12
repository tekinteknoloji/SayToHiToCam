@echo off
setlocal
title SayToHiToCam - Kamera Paneli
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo HATA: Python ortami bulunamadi. README.md kurulum adimlarini uygulayin.
    pause
    exit /b 1
)

if not exist "%~dp0dashboard.py" (
    echo HATA: dashboard.py bulunamadi.
    pause
    exit /b 1
)

echo Kamera paneli baslatiliyor...
echo Adres: http://localhost:5050
echo Tarayici otomatik acilacak. Sifre gerekmez.
echo Uygulama calisirken bu pencereyi acik tutun.
echo.
"%~dp0.venv\Scripts\python.exe" -u "%~dp0dashboard.py"
set "APP_EXIT_CODE=%ERRORLEVEL%"
echo.
echo Kamera paneli kapandi. Cikis kodu: %APP_EXIT_CODE%
pause
exit /b %APP_EXIT_CODE%
