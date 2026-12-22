# DiscoWars Overlay-Editor – Kurzanleitung

![Editor mit Kreidetafel-Stil](editor.png)

## Installieren
`DiscoWars-Setup-<Version>.exe` aus den GitHub-Releases (Tag `discowars-v…`) ausführen.
ffmpeg ist dabei. Startmenü: *DiscoWars Overlay-Editor*.

## Eine Folge in 6 Schritten
1. **Datei › Video wählen…** (oder Video aufs Fenster ziehen). Ohne Video geht es auch,
   dann läuft die Zeitleiste über einen grauen Hintergrund.
2. **Einstellungen**: Titel, Personen (links/rechts), Produkte (Anzahl), Stil.
3. **Erfassen – empfohlen mit KI:** Reiter **KI (empfohlen)** (öffnet sich bei einem neuen
   Projekt von selbst) → *Prompt in Zwischenablage kopieren* → zusammen mit dem Video in eine
   Chat-KI (z. B. Gemini) geben → Antwort unten einfügen → im Prüfdialog abhaken. Die KI
   liefert alle Wertungen samt Zeiten und auf Wunsch das Transkript (SRT); danach nur noch
   in Tabelle, Text-Editor oder Zeitleiste nachbessern. Details: *Mit KI (empfohlen)* unten.

   **Ohne KI** geht es genauso vollständig per Tastatur beim Abspielen (in die Vorschau
   klicken; die Tasten wirken auch bei markierter Tabelle, nur nicht beim Tippen in eine
   Zelle oder ein Eingabefeld):

   | Taste | Wirkung |
   |---|---|
   | Leertaste | Abspielen / Pause |
   | ← / → | 5 s zurück / vor (mit Umschalt: 1 s), `,` / `.` ein Bild |
   | N | Jetzt im Test: nächstes Produkt |
   | Q + Ziffer | Punkte Person links (0 = 10, danach `+` oder `,` = halber Punkt) |
   | P + Ziffer | Punkte Person rechts (bei mehr Personen: F1–F4 + Ziffer) |
   | E | Ende der Verkostung |
   | A | Auflösung: Marke eingeben |
   | T | Endstand-Einblendung |
   | Strg+Z / Strg+Y | Rückgängig / Wiederholen |

   Korrigiert jemand seine Wertung, einfach nochmal Punkte erfassen – die spätere gilt.
   Oder alles als Text schreiben (siehe *Text-Editor*). Selten gebraucht: *Transkript › Regel-Vorschläge (ohne KI) …*
   schlägt aus einem importierten Transkript Ereignisse nach festen Regeln vor.
   Ist das Video nur ein Ausschnitt der Folge (oder beginnt später), passt **Bearbeiten ›
   Alle Zeiten verschieben …** (z. B. `-4:15`) alle Zeiten auf einmal an.
4. **Prüfliste** unten rechts muss „Alles in Ordnung“ zeigen (Klick auf eine Warnung
   springt zur Stelle).
5. **Datei › Speichern** (`.punkte.json`).
6. **Export › Overlay-Paket…** → Ordner. In VEGAS: Cursor an den Videostart, *Extras ›
   Skripterstellung › Skript ausführen…* → `Overlays_einfuegen.cs` → `platzierung.csv`.
   Zur Kontrolle vorher **Export › Kontrollvideo…**.

## Nachbearbeiten: Tabelle, Text-Editor, Zeitleiste
Alle drei zeigen dieselbe Ereignisliste; was man in einem ändert, steht sofort in den
anderen und in der Vorschau. Alles lässt sich mit **Strg+Z** rückgängig machen.

- **Zeitleiste:** Eine farbige Marke packen und ziehen verschiebt das Ereignis (das Bild
  läuft mit, die neue Zeit steht an der Marke). Klick auf eine Marke springt hin,
  mit **Umschalt** wird nur gesprungen.
- **Tabelle** (Reiter *Ereignisse*): Zelle markieren und F2 bzw. nochmal klicken.
- **Text-Editor** (Reiter *Text-Editor*, **Strg+Umschalt+T**): die ganze Folge als Text,
  eine Zeile pro Ereignis – auch ganz ohne KI der schnellste Weg, viele Zeilen auf einmal
  zu ändern, zu kopieren oder eine Folge komplett abzutippen:

  ![Text-Editor](text-editor.png)

  ```
  titel: WERTUNG
  personen: A=Sven, B=Lars
  produkte: 7
  stil: kreidetafel

  0:43,50  test      2
  1:07,76  punkte    2 Lars 6        | Ich gebe da eine Sechs
  1:15,02  punkte    2 Sven 7,5
  5:42,60  ende
  5:50,23  auflösung 2 Lidl
  6:55,90  endstand
  ```

  Person als Name oder Schlüssel (A/B, auch `links`/`rechts`), halbe Punkte als `7,5`
  oder `7+`, Notizen nach `|`, Kommentare mit `#`. Mit **Live** an wird jede gültige
  Änderung nach einer kurzen Pause übernommen; Fehler stehen mit Zeilennummer darunter
  (rot markiert), das Projekt bleibt dann unverändert, bis die Zeile stimmt.
  **Strg+T** setzt die Abspielposition als Zeit an den Anfang der Zeile (vorhandene Zeit
  wird ersetzt) – so tippt man beim Anschauen: Pause, Strg+T, `punkte 3 Lars 6`.
  **Strg+Leertaste** spielt ab/hält an, **Doppelklick** auf eine Zeile springt hin.
  *Kopieren als …* legt die Liste als Text, JSON oder XML in die Zwischenablage.

## Mit KI (empfohlen): Reiter „KI (empfohlen)“
![Reiter KI mit Prompt-Baukasten](ki-reiter.png)

Die KI liefert nur die *Vorgabe* (wer gibt wann wie viele Punkte, Auflösung, auf Wunsch
Titel/Personen/Produktanzahl); Gestaltung und Rendern macht der Editor. Kein
API-Schlüssel nötig, jede Chat-KI geht (ChatGPT, Claude, Gemini …).

1. Reiter **KI** (**Strg+Umschalt+K**). Oben wählen:
   - *KI bekommt*: **Video** (KI, die Videos ansehen kann, z. B. Gemini – Video dort mit
     hochladen) oder **Transkript** (vorher *Transkript › importieren* bzw. *Mit Whisper
     transkribieren*). Ein vorhandenes Transkript geht beim Video als Hilfe mit.
   - Antwortformat: JSON (am zuverlässigsten), XML oder Text.
   - *Bisherige Ereignisliste mitschicken*: die KI prüft, korrigiert und ergänzt eine schon
     erfasste Liste.
   - *Kontext*: Hinweise zu dieser Folge (wird im Projekt gemerkt).
   - *KI liefert auch das Transkript (SRT)*: die KI hängt nach der Ereignisliste das
     komplette Transkript als SRT-Untertitel an (Zeile `=== TRANSKRIPT (SRT) ===`, Sprecher als
     `[Sven]`, `[Lars]`, `[Sprecher]`). Der Editor speichert es im Projekt;
     *Transkript › Als SRT speichern …* schreibt eine `.srt`-Datei (z. B. für Untertitel in
     VEGAS oder YouTube). Ein Transkript braucht man also nicht vorher – der Transkript-Weg
     ist der KI-Weg.
2. **Prompt-Baukasten:** Der Prompt besteht aus Bausteinen nach den Säulen guter Prompts –
   **1 Rolle, 2 Aufgabe, 3 Kontext, 4 Ausgabeformat, 5 Grenzen** – plus **B** zwei
   Beispiele (Two-Shot) und Negativ-Beispiele („so nicht“) und **P** Selbstprüfung.
   Häkchen schaltet einen Baustein an/aus, rechts lässt sich der Text ändern (✎ = geändert,
   *Standardtext* setzt zurück), **+** fügt eigene Bausteine hinzu (z. B. „mögliche Marken“),
   ↑/↓ ändert die Reihenfolge. Platzhalter wie `{produkte}`, `{personen_liste}`,
   `{format_beschreibung}` oder `{beispiel1}` füllt der Editor aus dem Projekt; die Beispiele
   erscheinen automatisch im gewählten Antwortformat.
3. **Vorlagen:** *Speichern unter …* sichert den Baukasten als eigene Vorlage (für alle
   Projekte). Die eingebaute Vorlage **Universalprompt** bleibt immer unverändert verfügbar.
   Gleiche Vorlage + gleiches Projekt = exakt gleicher Prompt.
4. **Prompt in Zwischenablage kopieren**, im KI-Tool einfügen (plus Video), Antwort komplett
   kopieren.
5. Unten **Antwort einfügen** → *Prüfen und übernehmen …* (oder *KI › KI-Antwort einfügen …*,
   **Strg+Umschalt+V**). Format wird erkannt, Erklärtext drumherum stört nicht. Fehler stehen
   direkt darunter. Eine Antwort nur mit SRT-Transkript geht auch (wird direkt übernommen).
6. Im Prüfdialog stehen Sicherheit und Begründung der KI je Ereignis (unter 60 % nicht
   vorausgewählt), abweichende Projektangaben und – falls mitgeliefert – das Transkript zum
   Ab- oder Anhaken.
7. Danach wie oben in Tabelle, Text-Editor oder Zeitleiste nachbessern.

Die eigenen Prompt-Vorlagen liegen unter `%APPDATA%\DiscoWars\prompts\*.prompt.json` und
lassen sich als Datei weitergeben.

## Nach einem Absturz
Ungespeicherte Änderungen sichert der Editor jede Minute automatisch. Wurde er nicht richtig
beendet (Absturz, Stromausfall), fragt er beim nächsten Start, ob er sie **wiederherstellen**
soll. Danach wie gewohnt mit **Datei › Speichern** sichern. Lehnst du ab, liegt die Sicherung
vorerst noch unter *Datei › Automatische Sicherung wiederherstellen …*.

## Updates
Der Editor sucht beim Start nach einer neuen Version (abschaltbar unter *Hilfe › Beim Start
nach Updates suchen*). Gibt es eine, steht unten rechts **Jetzt aktualisieren**: ein Klick lädt
das Setup, prüft die Prüfsumme, schließt den Editor (vorher speichern), installiert mit
Windows-Abfrage nach Administratorrechten und startet neu. *Hilfe › Jetzt nach Updates suchen*
prüft sofort.

## Aussehen anpassen (Farben, Größen, Texte)
Im Reiter **Einstellungen › Aussehen** stellst du den Look ein. Die Vorschau zeigt jede
Änderung sofort – bei einem leeren Projekt mit Beispieldaten (Tabelle, „Jetzt im Test“ und
Produktleiste gleichzeitig; Schalter *Beispiel in der Vorschau zeigen*).

![Aussehen bearbeiten](aussehen.png)

- **Farbschema:** fertige Kombination (z. B. *Orange / Anthrazit*, *Blau / Nachtblau*, *Hell*)
  für Akzent, Platz 1, Kästen und Schrift. Danach lässt sich jede Farbe einzeln ändern.
- **Farben der Tabelle:** jede Farbe des gewählten Stils hat ein eigenes Farbfeld (z. B. bei
  der Kreidetafel Tafel, Holzrahmen, Kreide, Kreide je Person). Farbfeld anklicken – die
  Vorschau ändert sich schon beim Aussuchen.
- **Farben für „Jetzt im Test“ und Produktleiste:** Akzent (Orange), Kästen (Anthrazit),
  Schrift (Weiß), Nebenschrift und Deckkraft der Kästen.
- **Wo wirkt eine Farbe?** Maus über ein Farbfeld halten: die betroffenen Stellen leuchten in
  der Vorschau pink. ↺ setzt eine einzelne Farbe zurück, geänderte Farben stehen fett.
- **Größe & Position:** Regler für die Größe von Tabelle, „Jetzt im Test“ und Produktleiste,
  dazu feste Positionen (leer = automatisch).
- **Texte:** Überschriften und Beschriftungen des Stils.
- **Alles auf Stil-Standard zurücksetzen** stellt den Auslieferungszustand des Stils her.

Alles lässt sich mit Strg+Z rückgängig machen und wird in der Vorlage gespeichert.

## Vorlagen
Eine Vorlage merkt sich den Look einer Sendung: Stil mit allen Stil-Optionen, Titel,
Personen, Produktanzahl, Beschriftung, Ebenen, Tabellen-Dauer, Bildrate und Auflösung –
**keine** Ereignisse und kein Video.

- **Einstellungen › Vorlage › Speichern unter…**: aktuelle Einstellungen unter einem Namen sichern.
- **Vorlage bearbeiten:** Vorlage wählen, **Anwenden**, unter *Aussehen* anpassen, dann
  **Überschreiben** – die Vorlage hat jetzt den neuen Look.
- Vorlage in der Liste wählen und **Anwenden**: Einstellungen werden übernommen, die
  Ereignisse bleiben unverändert. **Strg+Z** macht das Anwenden rückgängig.
- **Als Standard**: die gewählte Vorlage wird für **Datei › Neu** (und den Programmstart)
  verwendet. „Werkseinstellung“ wählen und **Als Standard** stellt den Auslieferungszustand wieder her.
- Weitergeben (z. B. an Lars): **Datei › Vorlage exportieren…** speichert eine
  `*.vorlage.json`; der andere lädt sie mit **Datei › Vorlage importieren…** in seine Liste.

Die eigenen Vorlagen liegen im Programm-Datenordner unter `vorlagen\`
(Windows: `%APPDATA%\DiscoWars\vorlagen`, die Standard-Vorlage heißt `standard.vorlage.json`).

## Kommandozeile (optional)
```
DiscoWars.exe projekt.punkte.json            Editor mit Projekt öffnen
python -m discowars paket projekt.punkte.json ordner\
python -m discowars vorschau projekt.punkte.json kontrolle.mp4 --video folge.mp4
python -m discowars render projekt.punkte.json --frame 300 bild.png
python -m discowars csv2json wertungen.csv projekt.punkte.json
python -m discowars stile
```
