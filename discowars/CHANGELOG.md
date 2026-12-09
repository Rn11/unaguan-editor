# Änderungen – DiscoWars Overlay-Editor

Jeder Abschnitt `## <Version>` wird Release-Notiz und (gekürzt) Discord-Nachricht. Erster Satz
jedes Punkts: was neu ist und kurz, wie es geht.

## Unveröffentlicht

- **KI ist der empfohlene Weg:** Der Reiter „KI (empfohlen)“ steht jetzt vorn und öffnet sich bei einem neuen Projekt von selbst; ein Hinweis über der leeren Ereignisliste führt dorthin. Per Tastatur erfassen geht weiterhin genauso.

## Unveröffentlicht

Farben, Größen und Texte jedes Stils lassen sich jetzt einzeln anpassen – mit Live-Vorschau.

- **Aussehen-Editor:** Unter *Einstellungen › Aussehen* hat jede Farbe des Stils ein eigenes Farbfeld (z. B. Kästen Anthrazit, Schrift Weiß, Akzent Orange, bei der Kreidetafel Tafel, Rahmen und Kreide). Farbfeld anklicken – die Vorschau ändert sich schon beim Aussuchen; ↺ setzt eine Farbe zurück.
- **Farbschemata:** Fertige Kombinationen wie *Blau / Nachtblau* oder *Hell* mit einem Klick übernehmen und danach einzeln nachjustieren.
- **Wo wirkt die Farbe?** Maus über ein Farbfeld halten – die Stellen leuchten in der Vorschau pink.
- **Größen:** Regler für Tabelle, „Jetzt im Test“ und Produktleiste, dazu Deckkraft der Kästen.
- **Beispiel-Vorschau:** Bei leerem Projekt zeigt die Vorschau im Reiter *Einstellungen* Beispieldaten, damit man alles gleichzeitig sieht.
- **Vorlage überschreiben:** Vorlage anwenden, anpassen, *Überschreiben* – fertig bearbeitet.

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
