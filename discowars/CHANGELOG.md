# Änderungen – DiscoWars Overlay-Editor

Jeder Abschnitt `## <Version>` wird Release-Notiz und (gekürzt) Discord-Nachricht. Erster Satz
jedes Punkts: was neu ist und kurz, wie es geht.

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
