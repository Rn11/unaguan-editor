# Änderungen – DiscoWars Overlay-Editor

Jeder Abschnitt `## <Version>` wird Release-Notiz und (gekürzt) Discord-Nachricht. Erster Satz
jedes Punkts: was neu ist und kurz, wie es geht.

## Unveröffentlicht

Stabiler bei langen Sitzungen, beim Export, beim Speichern und beim Aktualisieren, dazu deutlich schneller.

- **Export deutlich schneller:** Overlay-Paket und Kontrollvideo entstehen je nach Stil etwa 1,4- bis 3-mal so schnell, am meisten beim Kassenbon und bei der Kreidetafel. Bilder und Dateien sind dabei genau dieselben wie vorher.
- **Flüssigere Vorschau:** Die Kreidetafel ist beim Abspielen und Bearbeiten etwa 4-mal so schnell gezeichnet, die übrigen Stile meist 2- bis 3-mal. Das hilft besonders bei vielen Produkten.
- **Große Projekte reagieren schneller:** Punkte eintragen, Einstellungen ändern und Rückgängig warten nicht mehr auf den Text-Editor, solange er nicht zu sehen ist.
- **Overlay-Paket sauber ersetzt:** Beim erneuten Export in denselben Ordner bleiben keine alten Bilder mehr zwischen den neuen liegen. VEGAS konnte solche Reste bisher als Teil einer Animation einlesen. Bei Abbruch oder Fehler bleibt das vorherige Paket vollständig erhalten.
- **Text-Editor verliert nichts mehr still:** Steht dort noch Text, der wegen eines Fehlers oder ohne *Live* nicht im Projekt ist, fragt der Editor vor *Neu*, *Öffnen* und dem Beenden nach. Beim Speichern weist er darauf hin.
- **Projekte lassen sich immer wieder öffnen:** Sehr hohe Produktnummern, etwa aus einer CSV-Datei, ergaben bisher ein Projekt, das sich speichern, aber nicht mehr öffnen ließ.
- **Speichern in Nextcloud und OneDrive:** Ist die Datei durch den Abgleich oder den Virenscanner kurz gesperrt, versucht es der Editor von selbst noch einmal. Kaputte Zeichen aus der Zwischenablage verhindern das Speichern nicht mehr.
- **Abbrechen wirkt immer:** Das Kontrollvideo lässt sich auch abbrechen, wenn das Laufwerk mit dem Video nicht mehr antwortet. Brichst du das Beenden ab, läuft ein Export weiter.
- **Fehlerprotokoll:** Bei einem unerwarteten Fehler sichert der Editor den Stand und schreibt Einzelheiten in `fehler.log` im Ordner `%APPDATA%\DiscoWars`.
- **Startet auch ohne Profilordner:** Ist der Ordner für Einstellungen nicht erreichbar, startet der Editor trotzdem.
- **Weitere Korrekturen:** Fehler in der Fortschrittsanzeige am Ende eines Exports behoben. Eine beschädigte Sicherung verdrängt keine ältere, lesbare mehr. Sehr lange Lücken in KI-Antworten und Transkripten frieren das Fenster nicht mehr ein.
- **Update hält schlechtes Internet aus:** Reißt die Verbindung beim Herunterladen ab, lädt der Editor an derselben Stelle weiter, statt von vorn zu beginnen. Ohne Internet, bei voller Festplatte oder wenn GitHub gestört ist, steht im Fenster jetzt auf Deutsch, was los ist.
- **Ein misslungenes Update macht nichts mehr kaputt:** Ist beim Aktualisieren eine Datei gesperrt oder das Setup bricht ab, bleibt die bisherige Version vollständig erhalten. Vorher konnten alte und neue Dateien gemischt liegen bleiben.
- **Noch offene Fenster:** Läuft der Editor ein zweites Mal, sagt das Update das vor dem Herunterladen. Beendet sich das Programm nicht, wird nichts ersetzt und kein zweites gestartet.
- **Aufgeräumte Installation:** Beim Aktualisieren verschwinden veraltete Programmdateien, und nach dem Deinstallieren bleibt kein Rest im Programmordner.
- **Einstellungen gehen nicht mehr verloren:** Ist die Einstellungsdatei kurz gesperrt, etwa vom Virenscanner, wird sie nicht mehr mit leeren Werten überschrieben. Eine beschädigte Datei bleibt als Kopie mit der Endung `.kaputt` erhalten.
- **Update während der Arbeit:** Nach dem Speichern wird erst direkt vor dem Neustart gefragt. Änderungen, die während des Herunterladens entstanden sind, gingen vorher verloren.

## 0.5.0

Viele Fehler behoben, dazu schnellerer Export und flüssigere Vorschau.

- **Wiederherstellen nach Absturz:** Wurde der Editor nicht richtig beendet, bietet er beim nächsten Start von selbst an, die ungespeicherten Änderungen wiederherzustellen. Bei *Nicht wiederherstellen* bleibt die Sicherung vorerst im Menü *Datei* erreichbar. Zwei gleichzeitig offene Editoren überschreiben sich ihre Sicherungen nicht mehr.
- **Originalvideo geschützt:** Das Kontrollvideo kann das Originalvideo nicht mehr überschreiben. Abbruch oder Fehler lassen auch ein älteres Kontrollvideo unangetastet.
- **Rückgängig zeigt wieder den richtigen Stand:** Nach Strg+Z auf geänderte Punkte, Zeiten oder Namen zeigten Vorschau und Export noch die geänderten Werte. Außerdem geht ein inzwischen geladenes Transkript beim Rückgängigmachen nicht mehr verloren.
- **Entf löscht wieder in der Ereignistabelle:** Die Taste wirkt jetzt im Reiter *Ereignisse* und nicht mehr unbemerkt, während der Reiter *KI* offen ist.
- **Letzte Eingabe wird mitgespeichert:** Strg+S, Export und Schließen übernehmen auch den Text, in dem der Cursor gerade noch steht (Text-Editor, Titel, KI-Kontext).
- **Text-Editor überschreibt nichts mehr still:** Wurde das Projekt inzwischen woanders geändert, zeigt er das an, und du entscheidest mit *Übernehmen* oder *Verwerfen*. Leerer Titel, mehr als 30 Produkte, Zeiten vor 0:00 und Marken wie „Schoko (70%)“ funktionieren jetzt auch dort.
- **Tabelle:** Eine Zelle öffnen und unverändert bestätigen ändert den Wert nicht mehr. Bisher wurden dabei Zeiten und Punkte gerundet oder die Person ersetzt.
- **Punkte und Zeiten genauer:** Werte wie 7,25 werden vollständig angezeigt, krumme Summen nicht mehr als „8,“. Der CSV-Export behält Hundertstel auch nach 16 Minuten.
- **Kontrollvideo:** Ein Zeitbereich über das Videoende hinaus und ungerade Bildgrößen brechen nicht mehr mit einem Fehler ab.
- **Dateien:** Projekte im Format „Unicode“ lassen sich ins Fenster ziehen, Videos und Transkripte auch auf das Programmsymbol. Transkripte von Hugging-Face-Whisper behalten ihre Zeiten, und vor dem Überschreiben wird auch gefragt, wenn der Editor die Endung ergänzt.
- **Eigene Prompt-Bausteine:** Geschweifte Klammern, etwa in einem JSON-Beispiel, führen nicht mehr zu einem Fehler.
- **Schneller:** Das Overlay-Paket entsteht je nach Stil etwa 1,3- bis 3-mal so schnell (am meisten bei der LED-Anzeige) und braucht weniger Arbeitsspeicher. Die Vorschau bleibt auch mit langem Transkript flüssig, und Farben der Kreidetafel erscheinen beim Aussuchen schneller.

## 0.4.0

Farben, Größen und Texte jedes Stils lassen sich jetzt einzeln anpassen – mit Live-Vorschau. Außerdem: robuster bei kaputten oder unsinnigen Eingaben – Fehler werden verständlich auf Deutsch gemeldet statt das Programm abstürzen oder hängen zu lassen.

- **Aussehen-Editor:** Unter *Einstellungen › Aussehen* hat jede Farbe des Stils ein eigenes Farbfeld (etwa Kästen Anthrazit, Schrift Weiß, Akzent Orange, bei der Kreidetafel Tafel, Rahmen und Kreide). Farbfeld anklicken – die Vorschau ändert sich schon beim Aussuchen; ↺ setzt eine Farbe zurück.
- **Farbschemata:** Fertige Kombinationen wie *Blau / Nachtblau* oder *Hell* mit einem Klick übernehmen und danach einzeln nachjustieren.
- **Wo wirkt die Farbe?** Maus über ein Farbfeld halten – die Stellen leuchten in der Vorschau pink.
- **Größen:** Regler für Tabelle, „Jetzt im Test“ und Produktleiste, dazu Deckkraft der Kästen.
- **Beispiel-Vorschau:** Bei leerem Projekt zeigt die Vorschau im Reiter *Einstellungen* Beispieldaten, damit man alles gleichzeitig sieht.
- **Vorlage überschreiben:** Vorlage anwenden, anpassen, *Überschreiben* – fertig bearbeitet.
- **KI ist der empfohlene Weg:** Der Reiter „KI (empfohlen)“ steht jetzt vorn und öffnet sich bei einem neuen Projekt von selbst; ein Hinweis über der leeren Ereignisliste führt dorthin. Per Tastatur erfassen geht weiterhin genauso.
- **Kaputte Projektdateien:** Beschädigte, leere, fremde oder unsinnige Dateien (etwa 1 Milliarde Produkte, Bildgröße 0, Zeit „unendlich“) werden beim Öffnen mit einer klaren Meldung abgelehnt; vorher konnte der Editor dabei hängen bleiben oder abstürzen. Dateien im Format „Unicode“ (UTF-16, z. B. aus dem Windows-Editor oder Excel „Unicode-Text“) lassen sich jetzt öffnen.
- **KI-Antworten und Text-Editor:** Riesige Zahlen, „unendlich“ oder „NaN“ in einer KI-Antwort oder im Text-Editor ergeben jetzt eine Fehlerzeile statt eines Absturzes. Ebenso eine Produktbezeichnung wie `{n.x}` oder mit riesiger Breite.
- **Kontrollvideo mit kaputtem Video:** Ist das Video beschädigt, unvollständig oder kein Video, sagt der Editor das direkt und hinterlässt keine leere MP4 mehr. Volle Platte und fehlende Schreibrechte werden als solche gemeldet.

## 0.3.0

Die KI liefert jetzt auch das Transkript – als SRT-Untertitel-Datei.

- **Transkript von der KI:** Im Reiter „KI“ *KI liefert auch das Transkript (SRT)* anhaken (bei Video voreingestellt) – die KI hängt das komplette Transkript mit Sprechern wie `[Sven]` an ihre Antwort, beim Einfügen wird es mit ins Projekt übernommen. Ein eigenes Transkript vorher ist damit nicht mehr nötig.
- **SRT speichern:** *Transkript › Als SRT speichern …* schreibt das Transkript des Projekts als `.srt`, z. B. für Untertitel in VEGAS oder YouTube. Das Transkript wird in der Projektdatei gespeichert und ist beim nächsten Öffnen wieder da.
- **Einfacher:** Ein importiertes Transkript öffnet keinen Vorschlagsdialog mehr, sondern geht direkt in den KI-Prompt. Die Regel-Vorschläge ohne KI gibt es weiter unter *Transkript › Regel-Vorschläge (ohne KI) …*.

## 0.2.0

KI-Vorgaben und ein Editor zum Nachbearbeiten – mit oder ganz ohne KI.

- **Text-Editor:** Reiter „Text-Editor“ (Strg+Umschalt+T) zeigt die ganze Folge als Text, eine Zeile pro Ereignis wie `1:07,8 punkte 2 Sven 7` – einfach tippen, die Vorschau ändert sich live. Titel, Personen, Produktanzahl und Stil stehen als Kopfzeilen darüber, Fehler mit Zeilennummer darunter; Strg+T setzt die Abspielposition ein, Doppelklick springt zur Stelle, alles mit Rückgängig.
- **Zeitleiste:** Ereignismarke mit der Maus packen und ziehen verschiebt das Ereignis. Mit Umschalt wird nur gesprungen.
- **Prompt-Baukasten:** Neuer Reiter „KI“ baut einen einheitlichen, exakten Prompt für jede KI (ChatGPT, Claude, Gemini) – „Prompt kopieren“, zusammen mit dem Video oder Transkript einfügen, fertig. Die Bausteine folgen den Säulen guter Prompts (Rolle, Aufgabe, Kontext, Ausgabeformat, Grenzen) plus zwei Beispiele, Negativ-Beispiele und Selbstprüfung; jeder Baustein lässt sich an-/abschalten, umschreiben und um eigene ergänzen, als Vorlage speichern, und der eingebaute „Universalprompt“ bleibt immer da.
- **Kontext und Prüfen lassen:** Im Reiter „KI“ Hinweise zur Folge eintragen und auf Wunsch die bisherige Liste mitschicken, damit die KI sie prüft und ergänzt. Alles wird im Projekt gemerkt.
- **KI-Antwort einfügen:** Antwort im Reiter „KI“ unten einfügen (oder *KI › KI-Antwort einfügen*) – JSON, XML oder Text, auch mit Erklärtext drumherum. Die KI kann Titel, Personen, Produktanzahl und Stil mitliefern und je Ereignis Sicherheit und Begründung nennen; im Prüfdialog einzeln abhaken.
- **Kopieren als:** Im Text-Editor legt *Kopieren als* die Liste als Text, JSON oder XML in die Zwischenablage, z. B. zum Weitergeben.
- **Updates:** Der Editor meldet beim Start neue Versionen, „Jetzt aktualisieren“ unten rechts installiert sie mit einem Klick (wie beim CS2 Clipper). Abschaltbar im Menü Hilfe.

## 0.1.0

Erste Version des Overlay-Editors für DiscoWars (Discounter Wars).

- Ereignisse (Jetzt im Test, Punkte, Ende, Auflösung, Endstand) beim Abspielen per Tastendruck erfassen, in einer Tabelle nachbearbeiten, Rückgängig/Wiederholen
- Live-Vorschau der Einblendungen über dem Video
- 10 Stile (u. a. Kreidetafel, Kassenbon, LED, Pop-Art) mit Reglern für Größe, Position und Farbe
- Vorschläge aus einem Transkript (Whisper-JSON, SRT, VTT, TXT) nach festen Regeln, ohne KI
- Optional: Prompt für ein Chat-KI-Tool kopieren und dessen Antwort als Ereignisse übernehmen
- Export als Overlay-Paket für VEGAS (PNG-Ebenen, platzierung.csv, Skript zum automatischen Einfügen) und als Kontrollvideo
- Prüfliste für fehlende Punkte, doppelte Nummern und Ähnliches; automatische Sicherung
- Bearbeiten › Alle Zeiten verschieben … (Zeitversatz, z. B. wenn das Video gekürzt wurde)
- Vorlagen: Look einer Sendung (Stil, Personen, Ebenen, Bildformat …) speichern, anwenden (mit Rückgängig), als Standard für Datei › Neu setzen und als `*.vorlage.json` weitergeben
- Produktleiste: lange Markennamen werden verkleinert und notfalls mit „…“ gekürzt statt über den Rand zu laufen
- CSV aus Excel (Windows-Kodierung, Komma als Trennzeichen) wird gelesen; verständliche Fehlermeldungen bei kaputten Dateien und fehlenden Schreibrechten
