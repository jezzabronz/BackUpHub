# Installs the real installer on this computer, looks at what it shows, updates it and removes it. For GitHub's machines.
$ErrorActionPreference = 'Stop'
$setup = (Resolve-Path dist\BackUpHub-Setup.exe).Path; $program = "$env:ProgramFiles\BackUpHub"; $settings = "$env:ProgramData\BackUpHub"
New-Item -ItemType Directory -Force screens | Out-Null
function Shot($name) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object Drawing.Bitmap $b.Width, $b.Height
  [Drawing.Graphics]::FromImage($i).CopyFromScreen($b.Location, [Drawing.Point]::Empty, $b.Size); $i.Save("$PWD\screens\$name.png")
}
function Install { $p = Start-Process $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=install.log' -Wait -PassThru; if ($p.ExitCode) { Get-Content install.log -Tail 40; throw "The installer ended with $($p.ExitCode)" } }
function Check($when) { curl.exe -skf https://127.0.0.1:8443/api/state; if ($LASTEXITCODE) { Get-Content "$settings\log.txt" -Tail 40; throw "It does not run $when" } }
Install; Check 'after installing'
$acl = (icacls $settings) -join ' '; $acl; if ($acl -match 'Users') { throw 'Other users can read the settings' }
$acl = (icacls "$program\web.crt") -join ' '; $acl; if ($acl -match 'Users:\S*\((F|M|W)') { throw 'Other users can change the certificate' }
if (-not (Test-Path "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\BackUpHub.lnk")) { throw 'It is not in the Start menu' }
if ((Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run').BackUpHub -notmatch '--tray') { throw 'The icon does not start with Windows' }
function Logs { Get-ChildItem "$env:LOCALAPPDATA\BackUpHub\*.txt" | ForEach-Object { $_.Name; Get-Content $_ } }
Start-Process "$program\desktop\BackUpHub.exe" "--code $((Get-Content "$settings\data\setup-code").Trim())"
Start-Sleep 20; Shot 'window'
$n = @(Get-Process BackUpHub | Where-Object { $_.Path -like "$program\desktop\*" }).Count
Start-Process "$program\desktop\BackUpHub.exe"; Start-Sleep 8
$m = @(Get-Process BackUpHub | Where-Object { $_.Path -like "$program\desktop\*" }).Count
Logs; "processes: $n, then $m"; if ($n -lt 2) { throw 'The icon or the window is not running' }; if ($m -ne $n) { throw 'A second start made a second copy' }
Install; Check 'after an update'
if (Get-Process | Where-Object { $_.Path -like "$program\desktop\*" }) { throw 'The old window still runs after an update' }
Start-Process "$program\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait; Start-Sleep 5
if (Test-Path $program) { Get-ChildItem -Recurse $program | Select-Object -First 20; throw 'It was not removed' }
if (Get-ScheduledTask BackUpHub -ErrorAction SilentlyContinue) { throw 'The service was not removed' }
if (-not (Test-Path "$settings\data")) { throw 'The settings were removed' }
'WINDOWS INSTALLER PASSED'
