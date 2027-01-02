; The installer for Windows. native/build.py makes dist\BackUpHub-Setup.exe from it.
[Setup]
AppId=BackUpHub
AppName=BackUpHub
AppVersion={#Version}
AppPublisher=BackUpHub
AppPublisherURL=https://github.com/jezzabronz/BackUpHub
DefaultDirName={autopf}\BackUpHub
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=BackUpHub-Setup
SetupIconFile=..\build\icon.ico
UninstallDisplayIcon={app}\desktop\BackUpHub.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
; service.ps1 closes what runs, only in our own folder
CloseApplications=no

[InstallDelete]
; Parts of an earlier version
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\desktop"

[Files]
Source: "service.ps1"; Flags: dontcopy
Source: "service.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\backuphub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
Source: "..\dist\desktop\BackUpHub\*"; DestDir: "{app}\desktop"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\BackUpHub"; Filename: "{app}\desktop\BackUpHub.exe"

[Registry]
Root: HKLM; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "BackUpHub"; ValueData: """{app}\desktop\BackUpHub.exe"" --tray"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\desktop\BackUpHub.exe"; Parameters: "{code:SetupCode}"; Description: "Open BackUpHub"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" remove"; Flags: runhidden; RunOnceId: "service"

[UninstallDelete]
Type: files; Name: "{app}\web.crt"

[Messages]
ConfirmUninstall=Remove %1? Your backups stay on the server, and the settings stay in C:\ProgramData\BackUpHub.

[Code]
function Service(Script, What: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), '-NoProfile -ExecutionPolicy Bypass -File "' + Script + '" ' + What, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  ExtractTemporaryFile('service.ps1');
  if not Service(ExpandConstant('{tmp}\service.ps1'), 'stop') then
    Result := 'The BackUpHub that is running could not be stopped. Restart the computer and try again.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not Service(ExpandConstant('{app}\service.ps1'), 'install') then
    RaiseException('The BackUpHub service did not start. See C:\ProgramData\BackUpHub\log.txt.');
end;

function SetupCode(Param: String): String;
var
  Code: AnsiString;
begin
  Result := '';
  if LoadStringFromFile(ExpandConstant('{commonappdata}\BackUpHub\data\setup-code'), Code) then
    Result := '--code ' + Trim(String(Code));
end;
