# DiscoWars Overlay-Editor – Bedienungsanleitung

Der DiscoWars Overlay-Editor erzeugt die Einblendungen für die Produktvergleiche der Serie **Discounter Wars** (kurz DiscoWars): die Punktetabelle, die Anzeige „Jetzt im Test“ und die Produktleiste mit der Auflösung. Empfohlen ist, die Wertungen von einer KI erfassen zu lassen: Der Editor baut den Prompt, du gibst ihn mit dem Video in eine Chat-KI und fügst die Antwort ein. Ohne KI geht es genauso vollständig per Tastatur beim Anschauen. Am Ende exportierst du ein Paket, das VEGAS automatisch einfügt.

Das Programm ist ein Schwester-Tool zum CS2 Clipper. Es hat eigene Releases (Tags `discowars-v…`) und ist mit dem CS2 Clipper nicht verbunden.

![Editor-Übersicht](images/discowars/00_editor_uebersicht.png)

**Inhalt**

1. [Was der Editor macht](#1-was-der-editor-macht)
2. [Installation](#2-installation)
3. [Eine Folge in sechs Schritten](#3-eine-folge-in-sechs-schritten)
4. [Erfassen: Tasten und Wege](#4-erfassen-tasten-und-wege)
5. [Stile](#5-stile)
6. [Vorlagen](#6-vorlagen)
7. [Export für VEGAS](#7-export-für-vegas)
8. [Häufige Fragen](#8-häufige-fragen)

---

## 1. Was der Editor macht

Pro Folge entsteht nur eine kleine **Ereignisliste**: wann ein Produkt im Test ist, wer wie viele Punkte gibt, wann die Verkostung endet und welche Marke sich hinter einer Nummer verbirgt. Alles andere rechnet das Programm selbst aus: Rangfolge, Summen, Animationen und wann welche Einblendung erscheint. Die Gestaltung ist fest eingebaut. Gleiche Ereignisliste ergibt immer genau die gleichen Bilder.

Die KI zeichnet also keine Bilder. Sie liefert nur die Ereignisliste (und auf Wunsch das Transkript) – das ist der empfohlene Weg zum Erfassen (Abschnitt 4.1). Alles Weitere macht der Editor.

## 2. Installation

1. Auf der Release-Seite des Repositorys den Eintrag mit dem Tag `discowars-v…` öffnen, zum Beispiel `discowars-v0.1.0`.
2. `DiscoWars-Setup-<Version>.exe` herunterladen und ausführen. Das Setup enthält ffmpeg.
3. Im Startmenü die Verknüpfung **DiscoWars Overlay-Editor** starten.

Alternativ gibt es `DiscoWars-<Version>-win64.zip` für einen Ordner ohne Installation. Die Prüfsummen stehen in `SHA256SUMS.txt`.

## 3. Eine Folge in sechs Schritten

1. **Video laden:** *Datei › Video wählen…* oder das Video direkt in das Fenster ziehen. Ohne Video geht es auch. Dann läuft die Zeitleiste über einen grauen Hintergrund.
2. **Einstellungen:** Im Reiter *Einstellungen* stellst du Titel, Personen (links und rechts), die Anzahl der Produkte und den Stil ein.
3. **Erfassen – empfohlen mit KI:** Reiter **KI (empfohlen)** (öffnet sich bei einem neuen Projekt von selbst), Prompt kopieren, mit dem Video in eine Chat-KI geben, Antwort einfügen und abhaken (Abschnitt 4.1). Ohne KI: Video abspielen und per Tastatur erfassen (Abschnitt 4.2).
4. **Prüfliste:** Unten rechts muss *Alles in Ordnung* stehen. Ein Klick auf eine Warnung springt zur Stelle, an der etwas fehlt.
5. **Speichern:** *Datei › Speichern* legt eine `.punkte.json` an.
6. **Exportieren:** *Export › Overlay-Paket…* wählt einen Ordner. Zur Kontrolle vorher *Export › Kontrollvideo…* nutzen.

Ist das Video nur ein Ausschnitt der Folge oder beginnt später, passt *Bearbeiten › Alle Zeiten verschieben…* alle Zeiten auf einmal an, zum Beispiel mit `-4:15`.

![Editor mit geladener Folge](images/discowars/01_editor_live.png)

Im Bild oben steht die Vorschau bei 2:40. Links oben läuft gerade die Anzeige „Jetzt im Test“ für Nr. 4, rechts unten sieht man die Punktetabelle. In der Ereignisliste rechts stehen alle erfassten Ereignisse mit Zeit, Typ, Person, Punkten und Zitat.

## 4. Erfassen: Tasten und Wege

Du kannst die Ereignisse auf zwei Wegen erfassen: **mit einer KI (empfohlen)** oder von Hand (Tastatur oder Text-Editor). Beide landen in derselben Ereignisliste, und du kannst sie mischen – z. B. KI-Vorgabe übernehmen und zwei Zeiten per Hand korrigieren.

### 4.1 Mit einer KI (empfohlen): Reiter „KI (empfohlen)“

![Reiter KI](images/discowars/05_ki_reiter.png)

Die KI liefert eine *Vorgabe*: wer wann wie viele Punkte gibt, die Auflösung und auf Wunsch Titel, Personen und Produktanzahl. Gestaltung und Rendern bleiben im Programm. Du brauchst nur einen Chat (ChatGPT, Claude, Gemini …), keinen API-Schlüssel.

1. Reiter **KI (empfohlen)** öffnen (erster Reiter, Strg+Umschalt+K; bei einem neuen Projekt schon offen). Wähle, was die KI bekommt: das **Video** (KI, die Videos ansehen kann, z. B. Gemini) oder das **Transkript**, dazu das Antwortformat (JSON empfohlen). Unter *Kontext* stehen Hinweise zur Folge, z. B. „Produkt 4 wurde zweimal probiert“. Mit *KI liefert auch das Transkript (SRT)* hängt die KI das komplette Transkript als Untertitel-Datei an; der Editor speichert es im Projekt, und *Transkript › Als SRT speichern …* schreibt daraus eine `.srt`-Datei.
2. Der **Prompt-Baukasten** setzt den Prompt aus Bausteinen nach den Säulen guter Prompts zusammen: **1 Rolle, 2 Aufgabe, 3 Kontext, 4 Ausgabeformat, 5 Grenzen**, dazu zwei Beispiele (Two-Shot), Negativ-Beispiele und eine Selbstprüfung. Bausteine lassen sich an- und abschalten, umschreiben, verschieben und um eigene ergänzen. Platzhalter wie `{produkte}` füllt der Editor aus dem Projekt.
3. Mit *Speichern unter …* wird daraus eine eigene Vorlage. Die eingebaute Vorlage **Universalprompt** bleibt immer verfügbar; gleiche Vorlage und gleiches Projekt ergeben immer exakt denselben Prompt.
4. **Prompt in Zwischenablage kopieren**, im KI-Tool zusammen mit dem Video einfügen, Antwort komplett kopieren.
5. Unten **Antwort einfügen** und *Prüfen und übernehmen …*. JSON, XML oder Text wird automatisch erkannt. Im Prüfdialog stehen je Ereignis Sicherheit und Begründung der KI; unsichere (unter 60 %) sind nicht vorausgewählt. Ein mitgeliefertes Transkript übernimmst du mit dem Häkchen unten im Dialog.

### 4.2 Ohne KI: von Hand mit der Tastatur

Klicke einmal in die Vorschau, damit das Fenster den Fokus hat. Die Tasten wirken auch, wenn eine Tabelle markiert ist. Nicht wirken sie beim Tippen in einer Zelle oder einem Eingabefeld.

| Taste | Wirkung |
|---|---|
| Leertaste | Abspielen / Pause |
| ← / → | 5 s zurück / vor (mit Umschalt: 1 s). `,` und `.` springen um ein Bild |
| **N** | „Jetzt im Test“: nächstes Produkt |
| **Q** + Ziffer | Punkte für die Person links (0 = 10). Danach `+` oder `,` für einen halben Punkt |
| **P** + Ziffer | Punkte für die Person rechts. Bei mehr als zwei Personen F1 bis F4 + Ziffer |
| **E** | Ende der Verkostung |
| **A** | Auflösung: Markenname eingeben |
| **T** | Endstand-Einblendung |
| Strg+Z / Strg+Y | Rückgängig / Wiederholen |
| Entf | markiertes Ereignis löschen |
| Doppelklick in der Tabelle | 1 s vor das Ereignis springen |

Korrigiert jemand seine Wertung, drückst du einfach noch einmal die Punkte. Die spätere Eingabe gilt.

Eine Folge braucht so etwa 30 Tastendrücke. Mit doppelter Abspielgeschwindigkeit und Sprüngen mit → dauert das ungefähr 10 bis 15 Minuten. Wenn eine Zeit daneben liegt, passt du sie in der Tabelle an.

### 4.3 Nachbearbeiten: Text-Editor und Zeitleiste

![Text-Editor](images/discowars/04_text_editor.png)

Der Reiter **Text-Editor** (Strg+Umschalt+T) zeigt die ganze Folge als Text, eine Zeile pro Ereignis:

```
0:43,50  test      2
1:07,76  punkte    2 Lars 6        | Ich gebe da eine Sechs
5:42,60  ende
5:50,23  auflösung 2 Lidl
6:55,90  endstand
```

Darüber stehen Kopfzeilen wie `titel:`, `personen: A=Sven, B=Lars`, `produkte: 7`, `stil: kreidetafel`. Gültige Änderungen landen nach einer kurzen Pause in Vorschau und Tabelle (Schalter *Live*), Fehler stehen mit Zeilennummer darunter. **Strg+T** setzt die Abspielposition am Zeilenanfang ein, **Strg+Leertaste** spielt ab, **Doppelklick** springt zur Zeile. So geht eine Folge auch ganz ohne KI: anhalten, Strg+T, `punkte 3 Lars 6` tippen.

Auf der **Zeitleiste** packst du eine farbige Marke und ziehst sie, um das Ereignis zu verschieben. Mit Umschalt wird nur gesprungen. Alles lässt sich mit Strg+Z rückgängig machen.

### 4.4 Updates

Der Editor sucht beim Start nach einer neuen Version (abschaltbar im Menü *Hilfe*). Unten rechts erscheint dann **Jetzt aktualisieren**: ein Klick lädt, prüft und installiert das Update (Windows fragt nach Administratorrechten) und startet den Editor neu.

### Nebenweg: Regel-Vorschläge aus dem Transkript (optional)

Ein Transkript dient vor allem als Futter für den KI-Prompt. Über *Transkript › Transkript importieren…* lädst du eine Textdatei mit Zeitstempeln (Whisper-JSON, SRT, VTT oder TXT). Der Editor erkennt Formulierungen wie „ich gebe dem eine Sieben“, „bin da bei einer 6“, „Nummer 3“ oder „Nummer eins ist Aldi“ und schlägt unter *Transkript › Regel-Vorschläge (ohne KI) …* Ereignisse vor. Jeder Vorschlag zeigt, welche Formulierung erkannt wurde. Du hakst ab, was stimmt, und ordnest bei Bedarf die Person zu.

Der Editor erkennt die Personen nicht über die Stimme. Die Zuordnung machst du im Vorschlagsdialog. Ein fertiges Transkript kommt zum Beispiel aus Whisper, VEGAS, Premiere oder YouTube-Untertiteln. Transkribieren kann der Editor selbst nur, wenn `faster-whisper` installiert ist. Das ist im Setup nicht enthalten.

## 5. Stile

Der Editor hat zehn Stile. Jeder hat eigene Regler für Größe, Position und Farbe. Titel, Personennamen, Produktanzahl und welche Ebenen sichtbar sind, stellst du unabhängig vom Stil ein. Die Vorschau zeigt jede Änderung sofort über dem Video. Die Schriften sind eingebaut, deshalb sieht das Ergebnis auf jedem PC gleich aus.

![Auswahl der Stile](images/discowars/03_stile.png)

Das Bild zeigt je einen Stil bei Nr. 4 im Test, jeweils auf schwarzem Hintergrund, weil die Overlays transparent sind. Die Reihenfolge entspricht der Reihenfolge im Programm.

Der aktuell genutzte Stil ist **Kreidetafel**. Dazu gehört dieses Bild, das bei 2:40 entsteht:

![Kreidetafel-Overlay](images/discowars/02_overlay_kreidetafel.png)

### Farben, Größen und Texte anpassen

Unter *Einstellungen › Aussehen* passt du jeden Stil an. Die Vorschau zeigt jede Änderung sofort; bei einem leeren Projekt mit Beispieldaten, damit Tabelle, „Jetzt im Test“ und Produktleiste gleichzeitig zu sehen sind.

![Aussehen bearbeiten](images/discowars/aussehen.png)

1. **Farbschema** wählen, zum Beispiel *Orange / Anthrazit (Standard)*, *Blau / Nachtblau* oder *Hell*. Das setzt Akzent, Platz 1, Kästen und Schrift auf einmal.
2. Danach jede Farbe einzeln anpassen: Farbfeld anklicken und Farbe aussuchen. Die Vorschau ändert sich schon beim Aussuchen.
3. Nicht sicher, wo eine Farbe wirkt? Maus über das Farbfeld halten, die Stellen leuchten in der Vorschau pink.
4. Mit ↺ setzt du eine einzelne Farbe zurück. Geänderte Farben stehen fett.
5. Unter *Größe & Position* stellst du mit Reglern die Größe von Tabelle, „Jetzt im Test“ und Produktleiste ein.

Alles wird in der Vorlage gespeichert und lässt sich mit Strg+Z rückgängig machen.

## 6. Vorlagen

Eine Vorlage speichert den Look einer Sendung: Stil mit allen Einstellungen, Titel, Personen, Produktanzahl, Beschriftung, Ebenen, Dauer der Tabelle, Bildrate und Auflösung. **Nicht** gespeichert werden Ereignisse und Video.

- *Einstellungen › Vorlage › Speichern unter…* sichert die aktuellen Einstellungen unter einem Namen.
- Eine Vorlage bearbeiten: Vorlage wählen, **Anwenden**, unter *Aussehen* anpassen und **Überschreiben** drücken.
- Vorlage in der Liste wählen und **Anwenden**. Die Einstellungen werden übernommen, die Ereignisse bleiben. Strg+Z macht das Anwenden rückgängig.
- **Als Standard** legt fest, welche Vorlage *Datei › Neu* und den Programmstart bestimmt. Mit „Werkseinstellung“ kommst du zum Auslieferungszustand zurück.
- Zum Weitergeben nutzt du *Datei › Vorlage exportieren…*. Der Empfänger lädt die `*.vorlage.json` mit *Datei › Vorlage importieren…*.

Eigene Vorlagen liegen unter `%APPDATA%\DiscoWars\vorlagen`. Die Standard-Vorlage heißt `standard.vorlage.json`.

## 7. Export für VEGAS

*Export › Overlay-Paket…* schreibt einen Ordner mit:

- `tabelle/`, `jetzt_im_test/` und `produktleiste/`: transparente PNG-Dateien mit 1920×1080. Ruhige Strecken sind ein Bild mit Dauer, Animationen sind PNG-Folgen.
- `platzierung.csv`: Ebene, Startzeit, Dauer und Datei.
- `Overlays_einfuegen.cs`: das VEGAS-Skript, das drei Spuren anlegt und alles platziert.
- `ANLEITUNG.txt`.

Zum Einfügen in VEGAS setzt du den Cursor an den Videostart und wählst *Extras › Skripterstellung › Skript ausführen…*. Dann nimmst du `Overlays_einfuegen.cs` und danach `platzierung.csv`.

**Wichtig:** Das VEGAS-Skript ist in VEGAS Pro 20 noch nicht getestet. Vor der ersten echten Folge lohnt sich deshalb das Kontrollvideo.

## 8. Häufige Fragen

**Die Prüfliste zeigt Warnungen.** Meist fehlen Punkte oder eine Nummer ist doppelt. Ein Klick auf die Zeile springt zur Stelle.

**Die Zeiten passen nicht zum Video.** Mit *Bearbeiten › Alle Zeiten verschieben…* verschiebst du alle Ereignisse um denselben Betrag.

**Ich habe eine falsche Taste gedrückt.** Strg+Z macht es rückgängig.

**Die Schriftgröße passt nicht.** Unter *Aussehen › Größe & Position* stellst du die Größe von Tabelle, „Jetzt im Test“ und Produktleiste ein. Die Vorschau zeigt sofort, wie es aussieht.

---

_Stand: Version 0.1.0 (Tag `discowars-v0.1.0`). Änderungen stehen in `discowars/CHANGELOG.md` im Repository._
