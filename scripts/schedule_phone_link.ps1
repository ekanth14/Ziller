# Registers the Windows task "ZILLERS phone link" for the current user (no admin rights needed) and starts it.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1
# It starts whenever you sign in to Windows and waits for your phone. It opens no port. Run this again after updating ZILLERS:
# the program keeps its old code until it is restarted. To remove it:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1 -Remove
param([switch]$Remove, [string]$Name = 'ZILLERS phone link')
$ErrorActionPreference = 'Stop'

if ($Remove) {
    Stop-ScheduledTask -TaskName $Name
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    "Removed: $Name"
    exit 0
}

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'      # no console window
$script = Join-Path $root 'scripts\phone_link.py'
foreach ($file in $python, $script) { if (-not (Test-Path -LiteralPath $file)) { throw "Not found: $file" } }

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute "`"$python`"" -Argument "-B `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $Name
    # Only one may run (only_one in cryptoscope/phone_link): the new one would give up if the old one were still there.
    $old = $null
    for ($i = 0; $i -lt 40 -and [Threading.Mutex]::TryOpenExisting('Local\ZILLERS-phone-link', [ref]$old); $i++) {
        $old.Dispose()
        Start-Sleep -Milliseconds 250
    }
}
Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description 'Waits for the paired phone, so it can start and stop ZILLERS. Opens no port.' -Force | Out-Null
Start-ScheduledTask -TaskName $Name
Start-Sleep -Seconds 3
"$Name`: $((Get-ScheduledTask -TaskName $Name).State)"
