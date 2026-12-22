# ZILLERS one-click start: runs the dashboard and keeps it running until you stop it.
#
#   Desktop shortcut "ZILLERS" -> this script (hidden window). Double-click again while it runs: it just opens the page.
#   Desktop shortcut "Stop ZILLERS" -> scripts\zillers_stop.ps1
#
# What "keeps it running" means here:
#   - the dashboard is restarted if it exits or crashes (back-off 5 s, doubling to 5 min; reset after 10 min of uptime)
#   - it is restarted if it stops answering HTTP for ~2 minutes (a hung process, e.g. a stuck disk query)
#   - Windows is asked not to sleep from idle while it runs (SetThreadExecutionState; closing the lid or choosing
#     Sleep yourself still sleeps the PC)
#   - before every (re)start an orphaned fleet process of THIS project is stopped, so a crash can never leave a
#     second fleet trading next to a new one
# It never starts the trading fleet: press START ALL on the page (admin sign-in) as before.
# Logs: work\runtime\keepalive.log (supervisor), work\runtime\dashboard.out.log / dashboard.err.log (dashboard).
param([int]$Port = 8900, [switch]$NoBrowser)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root '.venv\Scripts\python.exe'
$Rt = Join-Path $Root 'work\runtime'
New-Item -ItemType Directory -Force -Path $Rt | Out-Null
$PidFile = Join-Path $Rt 'keepalive.pid'
$StopFile = Join-Path $Rt 'keepalive.stop'
$Log = Join-Path $Rt 'keepalive.log'
$Out = Join-Path $Rt 'dashboard.out.log'
$Err = Join-Path $Rt 'dashboard.err.log'
$Url = "http://127.0.0.1:$Port/"

function Write-KeepLog([string]$msg) {
    $line = '{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $msg
    try { Add-Content -Path $Log -Value $line -Encoding utf8 } catch {}
}

function Test-Dashboard {
    try {
        $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 15
        return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500)
    } catch [System.Net.WebException] {
        # a 401/403/404 still means the server answered
        return ($null -ne $_.Exception.Response)
    } catch { return $false }
}

function Test-PortBusy {
    try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', $Port); $c.Close(); return $true } catch { return $false }
}

function Stop-Tree([int]$procId) {
    if ($procId -gt 0) { & taskkill.exe /PID $procId /T /F 2>&1 | Out-Null }
}

function Stop-OrphanFleet {
    # fleet processes of this project only (python -m cryptoscope.orchestrator started from this folder)
    $rootLc = $Root.ToLowerInvariant()
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -and $_.CommandLine -like '*cryptoscope.orchestrator*' -and
        (($_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($rootLc)) -or
         $_.CommandLine.ToLowerInvariant().Contains($rootLc))
    } | Where-Object {
        # orphaned = its parent is gone (the dashboard that started it crashed or was killed); a fleet that another
        # live dashboard of this project still runs (e.g. a preview on another port) is left alone
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($_.ParentProcessId)" -ErrorAction SilentlyContinue
        -not $parent -or $parent.Name -ne 'python.exe'
    } | ForEach-Object {
        Write-KeepLog "stopping orphaned fleet process $($_.ProcessId)"
        Stop-Tree $_.ProcessId
    }
}

function Limit-LogSize([string]$path, [long]$maxBytes = 20MB) {
    if ((Test-Path $path) -and (Get-Item $path).Length -gt $maxBytes) {
        Move-Item -Force $path ($path + '.1')
    }
}

function Open-Page { if (-not $NoBrowser) { Start-Process $Url } }

# ---- one supervisor per port ---------------------------------------------------------------------------------------
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\ZILLERS-keepalive-$Port", [ref]$createdNew)
if (-not $createdNew) { Open-Page; exit 0 }            # already running: a second click just opens the page

if (-not (Test-Path $Py)) {
    Write-KeepLog "python not found at $Py; run the setup first"
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("ZILLERS: Python venv not found at`n$Py", 'ZILLERS') | Out-Null
    exit 1
}
if (Test-PortBusy) {
    # something else (start.bat, a preview) already serves this port: don't fight it
    Write-KeepLog "port $Port is already in use by another process; opening the page without supervising"
    Open-Page
    exit 0
}

Add-Type -Namespace Zillers -Name Power -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
'@
$ES_CONTINUOUS = [uint32]'0x80000000'; $ES_SYSTEM_REQUIRED = [uint32]1
[void][Zillers.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED)

Remove-Item -Force -ErrorAction SilentlyContinue $StopFile
Set-Content -Path $PidFile -Value $PID -Encoding ascii
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
Write-KeepLog "supervisor $PID started for $Url"

$backoff = 5
$pageOpened = $false
try {
    while (-not (Test-Path $StopFile)) {
        Stop-OrphanFleet
        Limit-LogSize $Out; Limit-LogSize $Err
        $started = Get-Date
        $proc = Start-Process -FilePath $Py -ArgumentList @('-m', 'cryptoscope.dashboard', '--port', "$Port") `
            -WorkingDirectory $Root -WindowStyle Hidden -PassThru -RedirectStandardOutput $Out -RedirectStandardError $Err
        $null = $proc.Handle                     # keeps the process handle so ExitCode can be read after it exits
        Set-Content -Path (Join-Path $Rt 'keepalive.child.pid') -Value $proc.Id -Encoding ascii
        Write-KeepLog "dashboard started (pid $($proc.Id))"

        $up = $false; $fails = 0; $reason = 'exited'
        while (-not $proc.HasExited) {
            if (Test-Path $StopFile) { $reason = 'stop requested'; break }
            Start-Sleep -Seconds 5
            if ($proc.HasExited) { break }
            if (Test-Dashboard) {
                if (-not $up) { Write-KeepLog "dashboard answering on $Url" }
                $up = $true; $fails = 0
                if (-not $pageOpened) { Open-Page; $pageOpened = $true }
            } elseif ($up) {
                $fails++
                if ($fails -ge 8) { $reason = 'not answering for ~2 min (hung)'; break }   # 8 x (5 s + up to 15 s)
            } elseif (((Get-Date) - $started).TotalMinutes -gt 10) {
                $reason = 'never answered within 10 min'; break
            }
        }
        if (-not $proc.HasExited) { Stop-Tree $proc.Id }
        $proc.WaitForExit(10000) | Out-Null
        $uptime = [int]((Get-Date) - $started).TotalSeconds
        $code = 'unknown'
        try { $code = $proc.ExitCode } catch {}
        Write-KeepLog "dashboard stopped: $reason (exit $code, up $uptime s)"
        if (Test-Path $StopFile) { break }

        if ($uptime -ge 600) { $backoff = 5 } else { $backoff = [Math]::Min($backoff * 2, 300) }
        Write-KeepLog "restarting in $backoff s"
        $waited = 0
        while ($waited -lt $backoff -and -not (Test-Path $StopFile)) { Start-Sleep -Seconds 1; $waited++ }
    }
} finally {
    Stop-OrphanFleet
    [void][Zillers.Power]::SetThreadExecutionState($ES_CONTINUOUS)
    Remove-Item -Force -ErrorAction SilentlyContinue $PidFile, (Join-Path $Rt 'keepalive.child.pid'), $StopFile
    Write-KeepLog "supervisor $PID stopped"
    $mutex.ReleaseMutex(); $mutex.Dispose()
}
