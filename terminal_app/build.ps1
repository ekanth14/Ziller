# Build ZILLERS Terminal and install it in its own folder with its own desktop shortcut.
#   powershell -NoProfile -ExecutionPolicy Bypass -File terminal_app\build.ps1
# The result needs nothing from this project: a window ("ZILLERS Terminal.exe") and an engine (engine\engine.exe) that
# the window starts inside the Windows sandbox. The practice account lives in data\ there and a rebuild never touches it.
param([string]$To = (Join-Path $env:USERPROFILE 'ZILLERS Terminal'), [switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Name = 'ZILLERS Terminal'

$open = Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($To + '\', 'OrdinalIgnoreCase') }
if ($open) { throw "$Name is open. Close its window, then build again." }

# the same build environment as desktop_app\build.ps1, so the trading venv (.venv) is never touched
$Venv = Join-Path $Root 'work\app-venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $Py)) {
    $Base = (Get-Content (Join-Path $Root '.venv\pyvenv.cfg') | Where-Object { $_ -like 'executable*' }) -replace '^executable\s*=\s*', ''
    & $Base -m venv $Venv
    & $Py -m pip install --disable-pip-version-check -q "pywebview>=5,<7" "pyinstaller>=6,<7"
    if ($LASTEXITCODE) { throw "pip install failed" }
}

$work = Join-Path $Root 'work\terminal-build'
$out = Join-Path $work 'out'
New-Item -ItemType Directory -Force -Path $work | Out-Null
Set-Content (Join-Path $work 'start_engine.py') 'from terminal_app.engine.__main__ import main; main()' -Encoding ascii
Set-Content (Join-Path $work 'start_window.py') 'from terminal_app.window import main; main()' -Encoding ascii
$common = @('--noconfirm', '--clean', '--log-level', 'WARN', '--onedir', '--paths', $Root, '--distpath', $out, '--specpath', $work,
    '--icon', (Join-Path $PSScriptRoot 'terminal.ico'))

& $Py -m PyInstaller @common --console --name engine --workpath (Join-Path $work 'engine') (Join-Path $work 'start_engine.py')
if ($LASTEXITCODE) { throw "building the engine failed" }
& $Py -m PyInstaller @common --windowed --name $Name --workpath (Join-Path $work 'window') `
    --add-data ((Join-Path $PSScriptRoot 'ui') + ';ui') (Join-Path $work 'start_window.py')
if ($LASTEXITCODE) { throw "building the window failed" }

# replace the program, keep data\
New-Item -ItemType Directory -Force -Path $To | Out-Null
foreach ($old in "$Name.exe", '_internal', 'engine', 'built_from') {
    $p = Join-Path $To $old
    if (Test-Path $p) { Remove-Item -Recurse -Force -Confirm:$false $p }
}
Copy-Item -Recurse (Join-Path $out "$Name\*") $To
Copy-Item -Recurse (Join-Path $out 'engine') $To
# a copy of the source it was built from, so tests/test_terminal_app_sandbox.py can see an outdated program
robocopy $PSScriptRoot (Join-Path $To 'built_from') *.py *.html *.css *.js /S /XD __pycache__ /NJH /NJS /NFL /NDL /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copying the source failed" }

if (-not $NoShortcut) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) "$Name.lnk"))
    $link.TargetPath = Join-Path $To "$Name.exe"
    $link.WorkingDirectory = $To
    $link.Description = 'Practice trading terminal with live prices, in its own sandbox'
    $link.Save()
}
$mb = (Get-ChildItem -Recurse -File $To -Exclude *.db | Measure-Object Length -Sum).Sum / 1MB
"{0} installed in {1} ({2:N0} MB)" -f $Name, $To, $mb
exit 0
