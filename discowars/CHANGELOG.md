# Änderungen – DiscoWars Overlay-Editor

## 0.2.0

KI-Vorgaben und ein Editor zum Nachbearbeiten – mit oder ganz ohne KI.

- **Text-Editor** (neuer Reiter, Strg+Umschalt+T): die ganze Folge als Text, eine Zeile pro Ereignis (`1:07,8  punkte 2 Sven 7`), dazu Titel, Personen, Produktanzahl und Stil als Kopfzeilen. Gültige Änderungen landen live in Vorschau und Tabelle, Fehler stehen mit Zeilennummer darunter. Strg+T setzt die Abspielposition ein, Doppelklick springt zur Stelle, alles mit Rückgängig
- **Zeitleiste:** Ereignismarken mit der Maus verschieben (Umschalt = nur springen)
- **KI-Auftrag erstellen** (KI-Menü): die KI bekommt das Transkript oder das Video selbst (z. B. Gemini), eigenen Kontext zur Folge und auf Wunsch die bisherige Liste zum Prüfen und Ergänzen
- KI-Antworten als **JSON, XML oder Text** – das Format wird erkannt, Erklärtext drumherum stört nicht. Die KI kann auch Titel, Personen, Produktanzahl und Stil vorgeben und je Ereignis Sicherheit und Begründung nennen; im Prüfdialog einzeln abhaken
- *Kopieren als* Text, JSON oder XML, z. B. zum Weitergeben oder für die KI
- Die Einstellungen des KI-Auftrags (Kontext, Quelle, Format) werden im Projekt gespeichert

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
