# Stop ZILLERS started by the "ZILLERS" desktop shortcut (scripts\zillers_keepalive.ps1):
# the supervisor, the dashboard and the trading fleet it runs. A running fleet sells everything it holds first, which can
# take a minute; what could not be sold stays in the book for the next START ALL.
$Root = Split-Path -Parent $PSScriptRoot
$Rt = Join-Path $Root 'work\runtime'
$StopFile = Join-Path $Rt 'keepalive.stop'
$py = Join-Path $Root '.venv\Scripts\python.exe'
if (Test-Path $py) {
    Push-Location $Root
    $sold = & $py -B -m cryptoscope.desk.sell_out
    Pop-Location
    if ($sold) { Add-Content -Path (Join-Path $Rt 'keepalive.log') -Encoding utf8 -Value ('{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $sold) }
}
Set-Content -Path $StopFile -Value (Get-Date -Format o) -Encoding ascii     # the supervisor exits its loop on this

function Stop-Tree([int]$procId) { if ($procId -gt 0) { & taskkill.exe /PID $procId /T /F 2>&1 | Out-Null } }

$child = Join-Path $Rt 'keepalive.child.pid'
if (Test-Path $child) { Stop-Tree ([int](Get-Content $child -Raw)) }        # dashboard + its fleet
Start-Sleep -Seconds 3
$sup = Join-Path $Rt 'keepalive.pid'
if (Test-Path $sup) {
    $supId = [int](Get-Content $sup -Raw)
    $p = Get-Process -Id $supId -ErrorAction SilentlyContinue
    if ($p) { $p.WaitForExit(15000) | Out-Null; if (-not $p.HasExited) { Stop-Tree $supId } }
}
# any orphaned fleet process of this project left behind
$rootLc = $Root.ToLowerInvariant()
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue | Where-Object {
    $_.CommandLine -and $_.CommandLine -like '*cryptoscope.orchestrator*' -and
    (($_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($rootLc)) -or
     $_.CommandLine.ToLowerInvariant().Contains($rootLc))
} | Where-Object {
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($_.ParentProcessId)" -ErrorAction SilentlyContinue
    -not $parent -or $parent.Name -ne 'python.exe'          # only orphans; a fleet run by another live dashboard stays
} | ForEach-Object { Stop-Tree $_.ProcessId }
Remove-Item -Force -ErrorAction SilentlyContinue $StopFile, $sup, $child
Add-Content -Path (Join-Path $Rt 'keepalive.log') -Encoding utf8 -Value ('{0:yyyy-MM-dd HH:mm:ss}  stopped from the Stop ZILLERS shortcut' -f (Get-Date))
