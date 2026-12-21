; Інсталятор «Препарати» для Windows (Inno Setup 6). Компілюється в GitHub Actions.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef OutputBase
  #define OutputBase "Preparaty-setup"
#endif

[Setup]
AppId={{6B8F4B52-9C1E-4D6A-9F3B-2B7C1D5E8A41}
AppName=Препарати
AppVersion={#AppVersion}
AppVerName=Препарати {#AppVersion}
AppPublisher=Препарати
DefaultDirName={autopf}\Preparaty
DefaultGroupName=Препарати
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\out
OutputBaseFilename={#OutputBase}
SetupIconFile=..\data\ui\icon.ico
UninstallDisplayIcon={app}\Preparaty.exe
UninstallDisplayName=Препарати
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
RestartApplications=no
MinVersion=10.0.17763

[Languages]
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Preparaty\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Препарати"; Filename: "{app}\Preparaty.exe"
Name: "{autodesktop}\Препарати"; Filename: "{app}\Preparaty.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Preparaty.exe"; Description: "{cm:LaunchProgram,Препарати}"; Flags: nowait postinstall skipifsilent
; оновлення з самої програми: інсталятор працює тихо (/SILENT /RELAUNCH=1) і після встановлення
; сам запускає програму знову
Filename: "{app}\Preparaty.exe"; Flags: nowait skipifnotsilent; Check: WantRelaunch

[Code]
function WantRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;
