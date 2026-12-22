@echo off
rem Sets up ZILLERS in this folder: Python environment, packages and the .env settings file. Safe to run again.
setlocal
cd /d "%~dp0"

set "PY="
for %%v in (3.12 3.11) do if not defined PY (
    py -%%v -c "" >nul 2>&1 && set "PY=py -%%v"
)
if not defined PY (
    python -c "import sys; sys.exit(sys.version_info[:2] not in ((3, 11), (3, 12)))" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo Python 3.11 or 3.12 is needed. Get it from https://www.python.org/downloads/ and run setup.bat again.
    goto failed
)

if not exist .venv\Scripts\python.exe %PY% -m venv .venv
if errorlevel 1 goto failed
echo Installing the Python packages. This takes a few minutes the first time.
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto failed

if not exist work\runtime mkdir work\runtime
if not exist .env (
    copy .env.example .env >nul
    echo Fill in ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD in the file that opens, then save it.
    start "" notepad .env
)
echo.
echo Setup is done. Open ZILLERS.exe, or start-in-browser.bat if Windows blocks the app.
pause
exit /b 0

:failed
echo Setup did not finish.
pause
exit /b 1
