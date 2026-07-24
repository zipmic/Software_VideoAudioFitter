@echo off
rem Bygger en VideoAudioFitter.exe i mappen dist\VideoAudioFitter
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Koer start.bat foerst, saa programmet er installeret.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pyinstaller
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --windowed ^
    --name VideoAudioFitter ^
    --collect-binaries imageio_ffmpeg ^
    --exclude-module tkinter ^
    --exclude-module PySide6.QtWebEngineCore ^
    main.py

echo.
echo Faerdig. Programmet ligger i dist\VideoAudioFitter\VideoAudioFitter.exe
echo Vil du bruge din egen ffmpeg, saa laeg ffmpeg.exe i samme mappe.
pause
