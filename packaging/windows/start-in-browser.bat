@echo off
rem Runs ZILLERS without the desktop app. Closing this window stops it.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Run setup.bat first.
    pause
    exit /b 1
)
echo ZILLERS runs on http://localhost:8900 while this window is open.
.venv\Scripts\python.exe -m cryptoscope.dashboard --port 8900
pause
