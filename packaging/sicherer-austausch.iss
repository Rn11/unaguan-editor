; Gemeinsamer Teil beider Installer (per #include). Erwartet: #define ExeName "..."
;
; Vor dem Kopieren werden exe und _internal der alten Version zur Seite gelegt (*.alt):
; - Gelingt die Installation, werden sie gelöscht. So bleiben keine veralteten Dateien liegen.
; - Bricht sie ab (Datei gesperrt, Datenträger voll, Abbrechen), kommt die alte Version zurück.
;   Inno Setup selbst stellt überschriebene Dateien beim Rückgängigmachen nicht wieder her.

[UninstallDelete]
Type: files; Name: "{app}\selftest.log"
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\.update-neu"
Type: filesandordirs; Name: "{app}\.update-alt"

[Code]
var
  AustauschOffen: Boolean;

function Loesche(const Pfad: String): Boolean;
begin
  Result := True;
  if DirExists(Pfad) or FileExists(Pfad) then Result := DelTree(Pfad, True, True, True);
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
