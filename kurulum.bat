@echo off
setlocal
title SayToHiToCam - Kurulum
cd /d "%~dp0"
python --version
if errorlevel 1 goto failure
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failure
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failure
".venv\Scripts\python.exe" modelleri_indir.py
if errorlevel 1 goto failure
echo.
echo Kurulum tamamlandi. baslat.bat dosyasini acabilirsiniz.
pause
exit /b 0
:failure
echo.
echo Kurulum tamamlanamadi. Yukaridaki hatayi ve KURULUM-VE-KULLANIM.md dosyasini kontrol edin.
pause
exit /b 1
