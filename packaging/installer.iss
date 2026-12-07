; Inno-Setup-Skript: baut CS2Clipper-Setup-<Version>.exe aus dist\CS2Clipper.
; Aufruf: iscc /DAppVersion=0.1.0 packaging\installer.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6C1E2F3A-8E2B-4C55-9B0D-2F4C1A7D5E91}
AppName=CS2 Clipper
AppVersion={#AppVersion}
AppPublisher=Max
DefaultDirName={localappdata}\Programs\CS2 Clipper
DefaultGroupName=CS2 Clipper
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=CS2Clipper-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\CS2Clipper.exe

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\CS2Clipper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\CS2 Clipper"; Filename: "{app}\CS2Clipper.exe"
Name: "{autodesktop}\CS2 Clipper"; Filename: "{app}\CS2Clipper.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CS2Clipper.exe"; Description: "{cm:LaunchProgram,CS2 Clipper}"; Flags: nowait postinstall skipifsilent
