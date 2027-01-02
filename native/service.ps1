# Used by the installer, as administrator: service.ps1 stop | install | remove
param([string]$what)
$ErrorActionPreference = 'Stop'
$program = "$env:ProgramFiles\BackUpHub"; $settings = "$env:ProgramData\BackUpHub"; $task = 'BackUpHub'
try {
  if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $task }
  for ($i = 0; $i -lt 20; $i++) {
    $ours = @(Get-Process | Where-Object { $_.Path -like "$program\*" })
    if (-not $ours) { break }
    $ours | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
  }
  if (@(Get-Process | Where-Object { $_.Path -like "$program\*" })) { exit 1 }
  if ($what -eq 'remove') { Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue }
  if ($what -ne 'install') { exit 0 }
  # The settings hold keys, so only administrators and Windows itself may read them.
  New-Item -ItemType Directory -Force $settings | Out-Null
  icacls $settings /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
  if ($LASTEXITCODE) { exit 1 }
  $action = New-ScheduledTaskAction -Execute "$program\backuphub.exe"
  $options = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask -TaskName $task -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $options -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
  Start-ScheduledTask -TaskName $task
  for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep 1
    $c = New-Object Net.Sockets.TcpClient
    try { $c.Connect('127.0.0.1', 8443); exit 0 } catch { } finally { $c.Dispose() }
  }
  exit 1
} catch { $_ | Out-String | Write-Host; exit 1 }
