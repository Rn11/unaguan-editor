; Inno-Setup-Skript: baut CS2Clipper-Setup-<Version>.exe aus dist\CS2Clipper.
; Aufruf: iscc /DAppVersion=0.1.0 packaging\installer.iss
;
; Installiert immer nur für den aktuellen Benutzer nach %LOCALAPPDATA%\Programs\CS2 Clipper
; (keine Adminrechte nötig, In-App-Updates laufen ohne UAC-Abfrage).
; Ältere Installationen an anderen Orten (z. B. C:\Program Files) werden erkannt und nach der
; Installation entfernt. Das braucht dort einmal Adminrechte (UAC), interaktiv mit Rückfrage,
; still nur mit /REMOVEOLD (so ruft das In-App-Update das Setup auf).
; Einstellungen liegen in %APPDATA%\CS2Clipper und bleiben immer erhalten.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppIdStr "6C1E2F3A-8E2B-4C55-9B0D-2F4C1A7D5E91"

[Setup]
AppId={{{#AppIdStr}}
AppName=CS2 Clipper
AppVersion={#AppVersion}
AppPublisher=Max
DefaultDirName={localappdata}\Programs\CS2 Clipper
DefaultGroupName=CS2 Clipper
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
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

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppIdStr}}_is1';

var
  OldUserDir: String;       // bisheriger Ort der Benutzer-Installation (vor dieser Installation)

function IsWritable(Dir: String): Boolean;
var
  P, Parent, F: String;
begin
  P := RemoveBackslashUnlessRoot(Dir);
  while (P <> '') and not DirExists(P) do
  begin
    Parent := ExtractFileDir(P);
    if (Parent = P) then Break;
    P := Parent;
  end;
  F := AddBackslash(P) + 'cs2clipper-schreibtest.tmp';
  Result := SaveStringToFile(F, 'x', False);
  if Result then DeleteFile(F);
end;

function SameDir(A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(A), RemoveBackslashUnlessRoot(B)) = 0;
end;

function HasParam(Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then Result := True;
end;

function MachineUninstaller(var Exe: String): Boolean;
var
  S: String;
begin
  Result := RegQueryStringValue(HKLM64, UninstKey, 'UninstallString', S)
         or RegQueryStringValue(HKLM32, UninstKey, 'UninstallString', S);
  if Result then
  begin
    Exe := RemoveQuotes(S);
    Result := FileExists(Exe);
  end;
end;

function InitializeSetup(): Boolean;
begin
  OldUserDir := '';
  if not RegQueryStringValue(HKCU, UninstKey, 'InstallLocation', OldUserDir) then OldUserDir := '';
  Result := True;
end;

procedure InitializeWizard();
begin
  // Früherer Ort ohne Schreibrechte (z. B. C:\Program Files): auf den Benutzerordner umziehen.
  if not IsWritable(WizardForm.DirEdit.Text) then
  begin
    Log('Bisheriger Ordner nicht beschreibbar, nehme Standard: ' + WizardForm.DirEdit.Text);
    WizardForm.DirEdit.Text := ExpandConstant('{localappdata}\Programs\CS2 Clipper');
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and not IsWritable(WizardDirValue) then
  begin
    MsgBox('In diesen Ordner darf das Setup nicht schreiben:' + #13#10 + WizardDirValue + #13#10#13#10 +
           'Bitte den vorgeschlagenen Ordner nehmen (' + ExpandConstant('{localappdata}\Programs\CS2 Clipper') +
           '). Dafür braucht es keine Administratorrechte, und Updates klappen später mit einem Klick.',
           mbError, MB_OK);
    Result := False;
  end;
end;

function AskRemove(What: String): Boolean;
begin
  if WizardSilent then
    Result := HasParam('/REMOVEOLD')
  else
    Result := MsgBox('Es gibt noch eine ältere Installation von CS2 Clipper:' + #13#10 + What + #13#10#13#10 +
                     'Soll sie entfernt werden? Windows fragt dafür einmal nach Administratorrechten. ' +
                     'Deine Einstellungen und Clips bleiben erhalten.', mbConfirmation, MB_YESNO) = IDYES;
end;

procedure RemoveOldInstalls();
var
  Exe, Dir: String;
  Code: Integer;
begin
  // 1) Installation "für alle Benutzer" (eigener Uninstall-Eintrag in HKLM, Verknüpfungen für alle)
  if MachineUninstaller(Exe) then
  begin
    Dir := ExtractFileDir(Exe);
    if not SameDir(Dir, ExpandConstant('{app}')) and AskRemove(Dir) then
    begin
      Log('Entferne Installation für alle Benutzer: ' + Exe);
      if not ShellExec('runas', Exe, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE,
                       ewWaitUntilTerminated, Code) then
        Log('Deinstallation nicht gestartet: ' + SysErrorMessage(Code))
      else
        Log('Deinstallation beendet, Code ' + IntToStr(Code));
    end;
  end;
  // 2) Frühere Benutzer-Installation an anderem Ort: Ordner löschen (Eintrag zeigt jetzt auf {app})
  if (OldUserDir <> '') and not SameDir(OldUserDir, ExpandConstant('{app}'))
     and FileExists(AddBackslash(OldUserDir) + 'CS2Clipper.exe') then
  begin
    if IsWritable(OldUserDir) then
    begin
      Log('Entferne alten Ordner: ' + OldUserDir);
      DelTree(OldUserDir, True, True, True);
    end
    else if AskRemove(OldUserDir) then
    begin
      Log('Entferne alten Ordner mit Adminrechten: ' + OldUserDir);
      ShellExec('runas', ExpandConstant('{cmd}'), '/c rmdir /s /q "' + OldUserDir + '"', '', SW_HIDE,
                ewWaitUntilTerminated, Code);
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then RemoveOldInstalls();
end;
