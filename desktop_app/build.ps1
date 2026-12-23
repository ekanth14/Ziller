# Build dist\ZILLERS.exe: the ZILLERS desktop window (desktop_app\zillers_app.py).
#   powershell -NoProfile -ExecutionPolicy Bypass -File desktop_app\build.ps1
# Uses its own build environment (work\app-venv: pywebview + PyInstaller), so the trading venv (.venv) is never
# touched. The exe holds only the window; ZILLERS itself still runs from this folder with .venv.
# -Portable leaves this folder's path out of the exe; it then looks for ZILLERS in the folder it is in (used for releases).
param([switch]$Portable)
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

$data = @()
if (-not $Portable) {
    Set-Content -Path (Join-Path $PSScriptRoot 'root.txt') -Value $Root -Encoding utf8 -NoNewline
    $data = @('--add-data', ((Join-Path $PSScriptRoot 'root.txt') + ';.'))
}
$work = Join-Path $Root 'work\app-build'
& $Py -m PyInstaller --noconfirm --clean --onefile --windowed --name ZILLERS `
    --icon (Join-Path $Root 'scripts\zillers.ico') `
    @data `
    --distpath (Join-Path $work 'out') --workpath $work --specpath $work `
    (Join-Path $PSScriptRoot 'zillers_app.py')
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# Windows cannot overwrite an exe that is running, but it can rename one: an open ZILLERS window keeps working, and the
# next start uses the new exe. The copy of the source next to it lets tests/test_desktop_app.py see an outdated exe.
$Dist = Join-Path $Root 'dist'
$Exe = Join-Path $Dist 'ZILLERS.exe'
New-Item -ItemType Directory -Force -Path $Dist | Out-Null
if (Test-Path $Exe) { Move-Item -Force $Exe (Join-Path $Dist 'ZILLERS.previous.exe') }
Move-Item (Join-Path $work 'out\ZILLERS.exe') $Exe
Copy-Item -Force (Join-Path $PSScriptRoot 'zillers_app.py') (Join-Path $Dist 'ZILLERS.built_from.py')
Get-Item (Join-Path $Root 'dist\ZILLERS.exe') | Select-Object FullName, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }
