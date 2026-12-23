; Inno-Setup-Skript: baut DiscoWars-Setup-<Version>.exe aus dist\DiscoWars.
; Aufruf: iscc /DAppVersion=0.1.0 packaging\discowars-installer.iss
; Installiert für alle Benutzer nach C:\Program Files\DiscoWars Overlay-Editor (wie CS2 Clipper, mit UAC).
; Einstellungen/Autosave liegen in %APPDATA%\DiscoWars und bleiben bei Updates erhalten.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define ExeName "DiscoWars.exe"

[Setup]
AppId={{B3D5F0A2-6E41-4B7C-9A2E-8D1C5F7E3A64}
AppName=DiscoWars Overlay-Editor
AppVersion={#AppVersion}
AppPublisher=Max
DefaultDirName={autopf}\DiscoWars Overlay-Editor
DefaultGroupName=DiscoWars Overlay-Editor
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\dist
OutputBaseFilename=DiscoWars-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\DiscoWars.exe
CloseApplications=yes
AppMutex=DiscoWarsRunning
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\DiscoWars\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\DiscoWars Overlay-Editor"; Filename: "{app}\DiscoWars.exe"
Name: "{autodesktop}\DiscoWars Overlay-Editor"; Filename: "{app}\DiscoWars.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DiscoWars.exe"; Description: "{cm:LaunchProgram,DiscoWars Overlay-Editor}"; Flags: nowait postinstall skipifsilent

#include "sicherer-austausch.iss"
