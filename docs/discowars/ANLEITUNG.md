# DiscoWars Overlay-Editor – Kurzanleitung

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
   Oder: **Transkript › Transkript importieren…** bzw. **KI › Prompt für KI kopieren**
   und Vorschläge übernehmen.
   Ist das Video nur ein Ausschnitt der Folge (oder beginnt später), passt **Bearbeiten ›
   Alle Zeiten verschieben …** (z. B. `-4:15`) alle Zeiten auf einmal an.
4. **Prüfliste** unten rechts muss „Alles in Ordnung“ zeigen (Klick auf eine Warnung
   springt zur Stelle).
5. **Datei › Speichern** (`.punkte.json`).
6. **Export › Overlay-Paket…** → Ordner. In VEGAS: Cursor an den Videostart, *Extras ›
   Skripterstellung › Skript ausführen…* → `Overlays_einfuegen.cs` → `platzierung.csv`.
   Zur Kontrolle vorher **Export › Kontrollvideo…**.

## Kommandozeile (optional)
```
DiscoWars.exe projekt.punkte.json            Editor mit Projekt öffnen
python -m discowars paket projekt.punkte.json ordner\
python -m discowars vorschau projekt.punkte.json kontrolle.mp4 --video folge.mp4
python -m discowars render projekt.punkte.json --frame 300 bild.png
python -m discowars csv2json wertungen.csv projekt.punkte.json
python -m discowars stile
```
