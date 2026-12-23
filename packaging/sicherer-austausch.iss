; Gemeinsamer Teil beider Installer (per #include). Erwartet: #define ExeName "..."
;
; Vor dem Kopieren werden exe und _internal der alten Version zur Seite gelegt (*.alt):
; - Gelingt die Installation, werden sie gelöscht. So bleiben keine veralteten Dateien liegen.
; - Bricht sie ab (Datei gesperrt, Datenträger voll, Abbrechen), kommt die alte Version zurück.
;   Inno Setup selbst stellt überschriebene Dateien beim Rückgängigmachen nicht wieder her.

[UninstallDelete]
Type: files; Name: "{app}\selftest.log"
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\_internal.alt"
Type: files; Name: "{app}\{#ExeName}.alt"
Type: filesandordirs; Name: "{app}\.update-neu"
Type: filesandordirs; Name: "{app}\.update-alt"

[Code]
var
  AustauschOffen: Boolean;

// Virenscanner halten gerade benutzte Dateien oft kurz fest, darum mehrere Versuche.
procedure Loesche(const Pfad: String);
var
  I: Integer;
begin
  for I := 1 to 20 do
  begin
    if DirExists(Pfad) then DelTree(Pfad, True, True, True)
    else if FileExists(Pfad) then DeleteFile(Pfad)      // DelTree löscht nur Ordner bzw. Muster
    else Exit;
    if DirExists(Pfad) or FileExists(Pfad) then Sleep(250);
  end;
  if DirExists(Pfad) or FileExists(Pfad) then Log('Nicht geloescht: ' + Pfad);
end;

procedure Beiseite(const Pfad: String);
begin
  Loesche(Pfad + '.alt');
  if (DirExists(Pfad) or FileExists(Pfad)) and not RenameFile(Pfad, Pfad + '.alt') then
    Log('Konnte nicht zur Seite gelegt werden, wird direkt ueberschrieben: ' + Pfad);
end;

procedure Zurueck(const Pfad: String);
begin
  if not (DirExists(Pfad + '.alt') or FileExists(Pfad + '.alt')) then Exit;
  Loesche(Pfad);
  if RenameFile(Pfad + '.alt', Pfad) then
    Log('Alte Version wiederhergestellt: ' + Pfad)
  else
    Log('Alte Version nicht wiederhergestellt: ' + Pfad);
end;

<event('CurStepChanged')>
procedure AustauschSchritt(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    AustauschOffen := True;
    Beiseite(ExpandConstant('{app}\_internal'));
    Beiseite(ExpandConstant('{app}\{#ExeName}'));
  end
  else if CurStep = ssPostInstall then
  begin
    AustauschOffen := False;
    Loesche(ExpandConstant('{app}\_internal.alt'));
    Loesche(ExpandConstant('{app}\{#ExeName}.alt'));
  end;
end;

<event('DeinitializeSetup')>
procedure AustauschEnde();
begin
  if not AustauschOffen then Exit;
  Zurueck(ExpandConstant('{app}\_internal'));
  Zurueck(ExpandConstant('{app}\{#ExeName}'));
end;
