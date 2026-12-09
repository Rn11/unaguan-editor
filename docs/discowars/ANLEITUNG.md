# DiscoWars Overlay-Editor – Kurzanleitung

![Editor mit Kreidetafel-Stil](editor.png)

## Installieren
`DiscoWars-Setup-<Version>.exe` aus den GitHub-Releases (Tag `discowars-v…`) ausführen.
ffmpeg ist dabei. Startmenü: *DiscoWars Overlay-Editor*.

## Eine Folge in 6 Schritten
1. **Datei › Video wählen…** (oder Video aufs Fenster ziehen). Ohne Video geht es auch,
   dann läuft die Zeitleiste über einen grauen Hintergrund.
2. **Einstellungen**: Titel, Personen (links/rechts), Produkte (Anzahl), Stil.
3. **Erfassen** beim Abspielen (in die Vorschau klicken; die Tasten wirken auch bei markierter Tabelle, nur nicht beim Tippen in eine Zelle oder ein Eingabefeld):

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
   Oder: **Transkript › Transkript importieren…** (Vorschläge nach festen Regeln) bzw.
   eine KI die Arbeit machen lassen (siehe *Mit KI*). Oder alles als Text schreiben
   (siehe *Text-Editor*).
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

## Mit KI (optional)
Die KI liefert nur die *Vorgabe* (wer gibt wann wie viele Punkte, Auflösung, auf Wunsch
Titel/Personen/Produktanzahl); Gestaltung und Rendern macht der Editor. Kein
API-Schlüssel nötig, es reicht ein normaler Chat.

1. **KI › KI-Auftrag erstellen…** (**Strg+Umschalt+K**):
   - *Die KI bekommt*: **Transkript** (jede Chat-KI; vorher *Transkript › importieren*
     oder *Mit Whisper transkribieren*) oder **Video direkt** (KI, die Videos ansehen kann,
     z. B. Gemini – dort das Video mit hochladen; ein vorhandenes Transkript geht als Hilfe mit).
   - *Antwortformat*: JSON (am zuverlässigsten), XML oder Text (wie im Text-Editor).
   - *Bisherige Ereignisliste mitschicken*: die KI prüft, korrigiert und ergänzt eine
     schon erfasste Liste (z. B. nach schnellem Durchtippen).
   - *Kontext*: freier Text, z. B. „Folge Eiskaffee, Sven links, Produkt 4 zweimal probiert“.
     Wird im Projekt gemerkt.
   - **In Zwischenablage kopieren** und im KI-Tool einfügen.
2. Die Antwort komplett kopieren und **KI › KI-Antwort einfügen…** (**Strg+Umschalt+V**).
   Format wird erkannt, Erklärtext drumherum stört nicht.
3. Im Prüfdialog stehen Sicherheit und Begründung der KI je Ereignis (unter 60 % nicht
   vorausgewählt) und abweichende Projektangaben zum Ab- oder Anhaken.
4. Danach wie oben in Tabelle, Text-Editor oder Zeitleiste nachbessern.

*KI › Auftrag erneut kopieren* kopiert mit den zuletzt gewählten Einstellungen.

## Vorlagen
Eine Vorlage merkt sich den Look einer Sendung: Stil mit allen Stil-Optionen, Titel,
Personen, Produktanzahl, Beschriftung, Ebenen, Tabellen-Dauer, Bildrate und Auflösung –
**keine** Ereignisse und kein Video.

- **Einstellungen › Vorlage › Speichern unter…**: aktuelle Einstellungen unter einem Namen sichern.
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
