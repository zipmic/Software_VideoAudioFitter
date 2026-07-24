@echo off
rem Starter VideoAudioFitter. Foerste gang hentes de noedvendige pakker.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Foerste opstart - installerer programmet. Det tager et par minutter...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 (
        echo.
        echo Python blev ikke fundet. Hent Python 3.11 eller nyere paa python.org
        echo og husk at saette flueben ved "Add Python to PATH" under installationen.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Noget gik galt under installationen.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" main.py %*
if errorlevel 1 pause
