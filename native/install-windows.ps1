# Installs the BackUpHub client, or updates it. Run in PowerShell as administrator:
#   irm https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/native/install-windows.ps1 | iex
# To remove it: $env:BACKUPHUB_REMOVE=1, then the same line. Settings in C:\ProgramData\BackUpHub are kept.
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open PowerShell with "Run as administrator", then try again.' }
$program = "$env:ProgramFiles\BackUpHub"; $home_ = "$env:ProgramData\BackUpHub"; $task = 'BackUpHub'
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
  Stop-ScheduledTask -TaskName $task
  Get-Process backuphub, restic -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$program\*" } | Stop-Process -Force
  Start-Sleep 2
}
if ($env:BACKUPHUB_REMOVE) {
  Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
  if (Test-Path $program) { Remove-Item -Recurse -Force $program }
  Write-Host "BackUpHub is removed. Its settings are still in $home_."; return
}
$zip = $env:BACKUPHUB_ZIP; $temp = Join-Path $env:TEMP "backuphub-$([guid]::NewGuid())"
New-Item -ItemType Directory $temp | Out-Null
try {
  if (-not $zip) {
    $zip = "$temp\client.zip"; $which = if ($env:BACKUPHUB_VERSION) { "download/v$env:BACKUPHUB_VERSION" } else { 'latest/download' }
    Invoke-WebRequest -UseBasicParsing "https://github.com/jezzabronz/BackUpHub/releases/$which/BackUpHub-windows-amd64.zip" -OutFile $zip
  }
  Expand-Archive $zip "$temp\new"
  if (-not (Test-Path "$temp\new\backuphub\backuphub.exe")) { throw 'The download is not complete. Try again.' }
  if (Test-Path $program) { Remove-Item -Recurse -Force $program }
  Move-Item "$temp\new\backuphub" $program
} finally { Remove-Item -Recurse -Force $temp }
# The settings hold keys, so only administrators and Windows itself may read them.
New-Item -ItemType Directory -Force $home_ | Out-Null
icacls $home_ /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
icacls $program /reset /T /Q | Out-Null
$action = New-ScheduledTaskAction -Execute "$program\backuphub.exe"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
$env:HUB_LOG = $null
Register-ScheduledTask -TaskName $task -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName $task
for ($i = 0; $i -lt 60; $i++) { Start-Sleep 1; if (Test-NetConnection 127.0.0.1 -Port 8443 -InformationLevel Quiet -WarningAction SilentlyContinue) { break } }
Write-Host "`nBackUpHub is running. Open https://localhost:8443 on this computer. The browser warns about the certificate, because this computer made it itself."
if (Test-Path "$home_\data\setup-code") { Write-Host "Setup code: $(Get-Content "$home_\data\setup-code")" }
