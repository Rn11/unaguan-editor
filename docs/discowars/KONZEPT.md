# DiscoWars Overlay-Editor – Konzept

Stand: 9. Dezember 2026 · Schwester-Tool im Repo `unaguan-editor`, unabhängig von CS2 Clipper.

## Ziel

Die Einblendungen für **DiscoWars (Discounter Wars)** – Punktetabelle, „Jetzt im Test“,
Produktleiste mit Auflösung – sollen Max und Lars **selbst** erzeugen können, ohne dass
eine KI dabei Bilder entwirft oder Folgen „versteht“. Die KI-Arbeit vom 8. Dezember
(Transkript, Ereignisse herausziehen, Stile, Paket) ist jetzt ein normales Programm.

## Grundidee: Daten rein, Bilder raus

```
 Video ──► Ereignisse erfassen ──► Ereignisliste (.punkte.json) ──► Renderer ──► Overlay-Paket ──► VEGAS
           (2 Wege, siehe unten)    das EINZIGE, was pro Folge       deterministisch,  PNG-Ebenen +
                                    neu entsteht                     10 Stile          VEGAS-Skript
```

Pro Folge ist nur eine kleine Ereignisliste neu, zum Beispiel:

| Zeit | Ereignis | Nr. | Person | Punkte / Name |
|---|---|---|---|---|
| 0:43,5 | Jetzt im Test | 2 | | |
| 1:07,8 | Punkte | 2 | Lars | 6 |
| 1:15,0 | Punkte | 2 | Sven | 7 |
| 5:42,6 | Ende Verkostung | | | |
| 5:50,2 | Auflösung | 2 | | Lidl |
| 6:55,9 | Endstand | | | |

Alles andere (Rangfolge, Summen, Animationen, wann die Tabelle ein- und ausblendet,
Korrekturen, Aufdecken der Marken) rechnet der Renderer daraus aus. Gleiche Liste = exakt
gleiche Bilder, jedes Mal.

## Zwei Wege, die Ereignisse zu erfassen

Empfohlen ist Weg 2 (KI). Das Programm zeigt den Reiter *KI (empfohlen)* als ersten und
öffnet ihn bei einem leeren Projekt; der Tastatur-Weg bleibt vollständig nutzbar.

1. **Von Hand per Tastatur (0 % KI, vollwertige Alternative).** Video im Editor laden, abspielen und
   an der richtigen Stelle eine Taste drücken: `N` = nächstes Produkt im Test,
   `Q` + Ziffer = Punkte für die Person links, `P` + Ziffer = Person rechts (`0` = 10,
   `+` danach = halber Punkt), `E` = Ende der Verkostung, `A` = Auflösung (Markenname),
   `T` = Endstand. Eine Folge braucht so etwa 30 Tastendrücke; mit doppelter Geschwindigkeit
   und Springen (`→` = +5 s) dauert das 10–15 Minuten. Zeiten lassen sich in der Tabelle
   nachjustieren („Zeit = aktuelle Position“). Alternativ alles im *Text-Editor* tippen
   (`1:07,8  punkte 2 Sven 7`, Strg+T setzt die Abspielposition ein).
2. **KI liefert eine Vorgabe – der empfohlene Weg (Max, 2026-12-09).** Der Reiter *KI* baut mit
   dem Prompt-Baukasten (Säulen Rolle, Aufgabe, Kontext, Ausgabeformat, Grenzen + Two-Shot-
   und Negativ-Beispiele + Selbstprüfung, speicherbar als Vorlage, eingebaut der
   „Universalprompt“) einen einheitlichen Auftrag: die KI bekommt das Transkript **oder das Video selbst**
   (KI mit Videoverständnis, z. B. Gemini), dazu freien Kontext vom Cutter und auf Wunsch
   die bisherige Liste zum Prüfen/Ergänzen. Sie antwortet mit einer *Vorgabe* – Ereignisse
   plus Projektangaben (Titel, Personen, Produktanzahl, Stil), je Ereignis mit Sicherheit
   und Begründung – als JSON, XML oder Text. *KI › KI-Antwort einfügen…* erkennt das Format,
   der Prüfdialog zeigt alles zum Abhaken. Die KI macht also nur das „dynamische Element“;
   Gestaltung und Rendern bleiben im Programm. Kostet einen Chat, keinen API-Schlüssel.
   Seit 0.3.0 liefert die KI auf Wunsch auch das **Transkript als SRT** mit (Max: „der
   Transkript-Weg IST der KI-Weg“); es wird im Projekt gespeichert (`transcript`) und lässt
   sich als `.srt` exportieren. Ein vorhandenes Transkript (Import/Whisper) geht weiter als
   Futter in den Prompt.

Beide Wege landen in derselben Ereignisliste; mischen ist erlaubt (z. B. KI-Vorgabe
übernehmen, dann zwei Zeiten per Hand korrigieren).

**Nebenweg (optional, eher selten): Regel-Vorschläge aus dem Transkript.** Ein importiertes
Transkript (Whisper-JSON, SRT, VTT, TXT) dient vor allem als Futter für den KI-Prompt. Unter
*Transkript › Regel-Vorschläge (ohne KI) …* erkennen zusätzlich feste deutsche Regeln
Formulierungen wie „ich gebe dem eine Sieben“ oder „Nummer eins ist Aldi“ und schlagen
Ereignisse zum Abhaken vor. Das bleibt als Fallback ohne KI drin, steht aber nicht mehr im
Vordergrund.

## Nachbearbeiten wie in einem Editor

Dieselbe Liste ist dreifach bearbeitbar, alles mit Rückgängig und Live-Vorschau:

- **Tabelle** – Zelle für Zelle.
- **Text-Editor** – die ganze Folge als Text (eine Zeile pro Ereignis, Kopfzeilen für
  Titel/Personen/Produkte/Stil), gültige Änderungen werden live übernommen, Fehler je
  Zeile angezeigt, Strg+T setzt die Abspielposition ein. Gleichzeitig das Text-Format,
  das eine KI liefern kann – KI-Vorgabe und Handarbeit sind also dasselbe.
- **Zeitleiste** – Ereignismarken mit der Maus verschieben.

## Gestaltung ohne KI: Stile als Vorlagen

Die zehn Entwürfe vom 8. Dezember sind feste Stile im Renderer: Karte, Balken, Show,
Sport, Säulen, Kassenbon, Regaletikett, LED-Anzeige, **Kreidetafel** (aktuell genutzt) und
Pop-Art. Je Stil gibt es Regler (Größe, Position, Akzentfarbe …); Titel, Personennamen,
Produktanzahl und Ebenen sind Projekt-Einstellungen. Die Vorschau zeigt sofort das
Ergebnis über dem Video. Schriften (alle SIL Open Font License) sind eingebaut, das
Aussehen ist also auf jedem PC gleich.

Ein neuer Stil ist eine Python-Funktion in `discowars/styles/` (zeichnet mit Pillow die
Tabelle aus vorberechneten Zeilen). Das ist Programmierarbeit, aber einmalig – nicht pro Folge.

## Ausgabe für VEGAS

*Export › Overlay-Paket…* schreibt denselben Aufbau wie das bisher gelieferte Paket:

- `tabelle/`, `jetzt_im_test/`, `produktleiste/` – transparente PNGs (1920×1080);
  ruhige Strecken als ein Bild mit Dauer, Animationen als PNG-Sequenz (59,94 Bilder/s),
  auf 256 Farben verkleinert
- `platzierung.csv` – Ebene, Startzeit, Dauer, Datei
- `Overlays_einfuegen.cs` – VEGAS-Skript, legt drei Spuren an und platziert alles
- `ANLEITUNG.txt`

Für eine 7-Minuten-Strecke dauert das unter einer Minute. *Export › Kontrollvideo…*
macht eine MP4 mit den Overlays über dem Video (oder grauem Hintergrund), um vor dem
Import alles anzusehen.

## Warum so (und nicht anders)

- **PNG-Paket statt Video mit Alpha:** ProRes 4444 mit Alpha ist in VEGAS laut Forum
  unzuverlässig und riesig; PNG + Skript ist klein und jede Ebene bleibt einzeln
  verschiebbar.
- **Regeln statt KI für Transkripte:** reproduzierbar, offline, kostenlos, nachvollziehbar
  (jede Vorschlagszeile sagt, welche Formulierung erkannt wurde). Die KI-Brücke bleibt
  als freiwillige Abkürzung.
- **Eigene App statt CS2-Clipper-Funktion:** DGA-tube (CS2) und DiscoWars sind getrennte
  Kanäle; eigenes Setup, eigene Versionen (Tags `discowars-v…`), CS2 Clipper bleibt
  unberührt.

## Grenzen / offen

- Das VEGAS-Skript ist in echtem VEGAS Pro 20 noch **nicht getestet** (siehe Paket vom 8.12.).
- Transkript-Regeln sind an einer Folge geeicht; Personen werden ohne Sprechererkennung
  nicht automatisch zugeordnet (im Vorschlagsdialog einstellbar).
- Transkription im Editor braucht ein zusätzlich installiertes `faster-whisper`
  (nicht im Setup, wäre über 1 GB).

## Nächste mögliche Schritte

1. VEGAS-Import mit einer echten Folge testen, ggf. Skript anpassen.
2. Eigene Stil-Vorlagen speichern/teilen (Farben, Position, Titel als Datei).
3. Sprechererkennung (links/rechts) für die Transkript-Vorschläge.
4. Optional: Transkription lokal mitliefern (eigenes Zusatzpaket) – meist unnötig, da die KI
   das SRT-Transkript liefert.
