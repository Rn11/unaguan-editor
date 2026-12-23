; Inno-Setup-Skript: baut CS2Clipper-Setup-<Version>.exe aus dist\CS2Clipper.
; Aufruf: iscc /DAppVersion=0.1.0 packaging\installer.iss
;
; Installiert für alle Benutzer nach C:\Program Files\CS2 Clipper (Max' Wunsch, 2026-12-08).
; Dafür fragt Windows nach Administratorrechten (UAC), auch beim In-App-Update.
; Frühere Benutzer-Installationen (bis 0.7 lag die App in %LOCALAPPDATA%\Programs\CS2 Clipper)
; werden nach erfolgreicher Installation still entfernt, samt Startmenü-Eintrag.
; Einstellungen liegen in %APPDATA%\CS2Clipper und bleiben immer erhalten.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define ExeName "CS2Clipper.exe"
#define AppIdStr "6C1E2F3A-8E2B-4C55-9B0D-2F4C1A7D5E91"

[Setup]
AppId={{{#AppIdStr}}
AppName=CS2 Clipper
AppVersion={#AppVersion}
AppPublisher=Max
DefaultDirName={autopf}\CS2 Clipper
DefaultGroupName=CS2 Clipper
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\dist
OutputBaseFilename=CS2Clipper-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\CS2Clipper.exe
; Läuft die App noch, wird sie zum Schließen aufgefordert statt mit "Zugriff verweigert" abzubrechen.
AppMutex=CS2ClipperRunning
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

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

#include "sicherer-austausch.iss"

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppIdStr}}_is1';

// Alte Installation "nur für mich" (HKCU-Eintrag) still entfernen, falls sie woanders liegt.
procedure RemoveUserInstall();
var
  S, Exe, Dir: String;
  Code, I: Integer;
begin
  if not RegQueryStringValue(HKCU, UninstKey, 'UninstallString', S) then Exit;
  Exe := RemoveQuotes(S);
  Dir := ExtractFileDir(Exe);
  if CompareText(RemoveBackslashUnlessRoot(Dir), RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) = 0 then Exit;
  if FileExists(Exe) then
  begin
    Log('Entferne alte Benutzer-Installation: ' + Dir);
    if Exec(Exe, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    begin
      // Der Uninstaller startet sich als Kopie neu und kehrt sofort zurück: auf das Ende warten.
      I := 0;
      while FileExists(Exe) and (I < 60) do
      begin
        Sleep(500);
        I := I + 1;
      end;
      Log('Alte Installation entfernt, Code ' + IntToStr(Code));
    end
    else
      Log('Deinstallation nicht gestartet: ' + SysErrorMessage(Code));
  end;
  // Reste und verwaister Eintrag. Den Ordner nur löschen, wenn er leer ist: Der Nutzer kann dort
  // eigene Dateien (Videos, Clips) abgelegt haben.
  if (Dir <> '') and DirExists(Dir) and not FileExists(AddBackslash(Dir) + 'CS2Clipper.exe') then
  begin
    DeleteFile(AddBackslash(Dir) + 'selftest.log');
    RemoveDir(Dir);
  end;
  RegDeleteKeyIncludingSubkeys(HKCU, UninstKey);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then RemoveUserInstall();
end;
