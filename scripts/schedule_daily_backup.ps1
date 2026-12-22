# Registers the Windows task "ZILLERS daily backup" for the current user (no admin rights needed).
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\schedule_daily_backup.ps1 [-At 20:30]
# If the PC is off or asleep at that time, the backup runs as soon as you are signed in again.
# To turn it off:  Unregister-ScheduledTask -TaskName 'ZILLERS daily backup'
param([string]$At = '20:30')
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'      # no console window
$script = Join-Path $root 'scripts\daily_backup.py'
foreach ($file in $python, $script) { if (-not (Test-Path -LiteralPath $file)) { throw "Not found: $file" } }

$action = New-ScheduledTaskAction -Execute "`"$python`"" -Argument "-B `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName 'ZILLERS daily backup' -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description 'Copies the ZILLERS trade records to work\backups\daily and checks they restore.' -Force | Out-Null
$next = (Get-ScheduledTaskInfo -TaskName 'ZILLERS daily backup').NextRunTime
"Scheduled daily at $At. Next run: $($next.ToString('yyyy-MM-dd HH:mm'))"
