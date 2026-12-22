# Build dist\ZILLERS.exe: the ZILLERS desktop window (desktop_app\zillers_app.py).
#   powershell -NoProfile -ExecutionPolicy Bypass -File desktop_app\build.ps1
# Uses its own build environment (work\app-venv: pywebview + PyInstaller), so the trading venv (.venv) is never
# touched. The exe holds only the window; ZILLERS itself still runs from this folder with .venv.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Base = (Get-Content (Join-Path $Root '.venv\pyvenv.cfg') | Where-Object { $_ -like 'executable*' }) -replace '^executable\s*=\s*', ''
$Venv = Join-Path $Root 'work\app-venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $Py)) {
    & $Base -m venv $Venv
    & $Py -m pip install --disable-pip-version-check -q --upgrade pip
}
& $Py -m pip install --disable-pip-version-check -q "pywebview>=5,<7" "pyinstaller>=6,<7"
if ($LASTEXITCODE) { throw "pip install failed" }

Set-Content -Path (Join-Path $PSScriptRoot 'root.txt') -Value $Root -Encoding utf8 -NoNewline
$work = Join-Path $Root 'work\app-build'
& $Py -m PyInstaller --noconfirm --clean --onefile --windowed --name ZILLERS `
    --icon (Join-Path $Root 'scripts\zillers.ico') `
    --add-data ((Join-Path $PSScriptRoot 'root.txt') + ';.') `
    --distpath (Join-Path $Root 'dist') --workpath $work --specpath $work `
    (Join-Path $PSScriptRoot 'zillers_app.py')
if ($LASTEXITCODE) { throw "PyInstaller failed" }
Get-Item (Join-Path $Root 'dist\ZILLERS.exe') | Select-Object FullName, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }
