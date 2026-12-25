# Bedienungsanleitung CS2 Clipper

Diese Anleitung zeigt dir, wie du mit CS2 Clipper aus deinen Aufnahmen Clips schneidest. Du brauchst keine Vorkenntnisse.

**Inhalt**

1. [Was die App macht](#1-was-die-app-macht)
2. [Installation](#2-installation)
3. [Notizen schreiben](#3-notizen-schreiben)
4. [Tab 1: Eingabe](#4-tab-1-eingabe)
5. [Tab 2: Timestamps](#5-tab-2-timestamps)
6. [Tab 3: Zuordnung](#6-tab-3-zuordnung)
7. [Tab 4: Player](#7-tab-4-player)
8. [Tab 5: Schneiden](#8-tab-5-schneiden)
9. [Häufige Probleme](#9-häufige-probleme)
10. [Updates und gespeicherte Einstellungen](#10-updates-und-gespeicherte-einstellungen)

---

## 1. Was die App macht

Du hast Aufnahmen (Videos) und eine Notiz mit Zeiten, etwa „bei 2:10 war der Ace“. CS2 Clipper

1. liest deine Notiz,
2. findet heraus, zu welchem Video welche Notiz gehört,
3. schneidet die Stellen als einzelne Clips aus.

Die App ändert deine Videos nicht. Die Clips landen in einem eigenen Ordner.

## 2. Installation

1. Öffne die Seite **Releases** des Projekts auf GitHub.
2. Lade die neueste Datei `CS2Clipper-Setup-…exe` herunter.
3. Starte die Datei und folge dem Installer. Windows fragt nach Administratorrechten, weil die App nach `C:\Program Files\CS2 Clipper` installiert wird. Mit **Ja** bestätigen.
4. Starte **CS2 Clipper** über das Startmenü oder die Desktop-Verknüpfung.

Ffmpeg, das Programm zum Schneiden, ist schon dabei. Du musst nichts extra installieren.

**Lieber ohne Installation?** Lade stattdessen `CS2Clipper-…-win64.zip`, entpacke sie in einen eigenen Ordner (z. B. in Dokumente) und starte `CS2Clipper.exe`. Auch diese Variante aktualisiert sich selbst.

Windows zeigt beim ersten Start manchmal eine Warnung („Windows hat den Computer geschützt“). Dann auf **Weitere Informationen** und **Trotzdem ausführen** klicken.

![Startfenster](images/01_eingabe_leer.png)

## 3. Notizen schreiben

Eine Notiz ist eine Textdatei (oder Text im Feld „Freitext“). Sie besteht aus **Videonamen** und **Zeiten**.

```
cs2_004:
0:00        3:20~       viel geschnibbelt
[23:45      24:02]                       <- vielleicht brauchbar
5:01:50~    5:02:42~                    <- h:mm:ss bei langen Videos
nix lol                                 <- Zeile ohne Zeit = nur eine Notiz
```

**Die Regeln:**

| Was | Beispiel | Bedeutung |
|---|---|---|
| Videoname | `cs2_004:` | Alles, was zu diesem Video gehört, steht darunter. Der Name muss zum Dateinamen passen, z. B. `cs2_004.mkv`. |
| Start und Ende | `12:30   12:55` | Der Clip geht von 12:30 bis 12:55. Start und Ende mit Tab oder Leerzeichen trennen. |
| Ungefähre Zeit | `3:20~` | Das `~` heißt „ungefähr“. Die App gibt dann etwas mehr Puffer dazu. |
| Kommentar | `… Ace auf B` | Alles nach den Zeiten ist ein Kommentar. Er steht später im Dateinamen. |
| Vielleicht | `[23:45   24:02]` | Eckige Klammern = „vielleicht brauchbar“. Solche Clips bekommen beim Schneiden „vielleicht“ in den Dateinamen und bleiben zeitlich zwischen den anderen. Auf Wunsch kommen sie in einen eigenen Unterordner. |
| Aussortiert | `x[23:45   24:02]` | Ein `x` vor der Klammer heißt „beim Sichten aussortiert“. Der Clip bleibt in der Notiz stehen, wird aber nie geschnitten. `x` löschen holt ihn zurück. |
| Stern | `*cs2_004:` | Der Stern heißt „Video ist schon in Vegas bearbeitet“. Solche Videos werden standardmäßig übersprungen. |
| Lange Videos | `5:01:50` | Stunden:Minuten:Sekunden. |

**Ein vollständiges Beispiel:**

```
*cs2_001:      schon in Vegas
0:01    0:03   erster Clip
2:10~   2:40   Ace auf B
[4:05   4:20]  vielleicht

cs2_002:       [Notiz]
0:45    1:05~  lustige Situation
```

Die App braucht außerdem Videonamen, die eine Zahl enthalten (z. B. `cs2_002`). Eine Zeile ohne Zeitangabe ist nur eine Notiz und wird nicht geschnitten.

## 4. Tab 1: Eingabe

![Tab Eingabe mit Dateien](images/02_eingabe_mit_dateien.png)

So gehst du vor:

1. **Videos**: Klicke auf **Videos hinzufügen …** oder **Ordner hinzufügen …**. Die App liest die Länge jedes Videos aus. Der Dialog öffnet sich im zuletzt benutzten Ordner (gilt auch für Notizdateien).
2. **Notizen**: Klicke auf **Notizdatei(en) hinzufügen …**. Du kannst auch mehrere Dateien nehmen. Alternativ schreibst du Notizen direkt in das Feld **Freitext**.
3. **Stern-Videos**: Die Checkbox **Videos mit Stern (* = schon in Vegas) einbeziehen** ist standardmäßig aus. Setze den Haken nur, wenn du diese Videos trotzdem schneiden willst.
4. Klicke auf **Einlesen und zuordnen →**. Die App wechselt zu Tab 2.

**Notizdatei weiter bearbeiten, während die App offen ist:** Die Checkbox **Notizdateien bei Änderungen automatisch neu einlesen** ist standardmäßig an. Speicherst du die Notizdatei in Notepad, Notepad++ oder einem anderen Programm, liest die App sie nach etwa einer halben Sekunde von selbst neu ein. Unten in der Statusleiste steht dann **Notizen neu eingelesen: …**.

- Was du gerade ausgewählt hast, bleibt ausgewählt. Der Player läuft weiter und zeigt die geänderten Clips sofort auf der Zeitleiste.
- Neue Clips werden gleich grün markiert.
- Speichern ohne echte Änderung löst nichts aus. Wenn die App selbst speichert (Korrekturen), liest sie die Datei nicht unnötig nochmal ein.
- Hast du in der App Korrekturen übernommen, aber noch nicht gespeichert, liest sie die Datei **nicht** neu ein, damit nichts verloren geht. Die Statusleiste sagt dir das. Speichern verweigert die App dann, damit deine Änderungen aus dem anderen Programm nicht überschrieben werden. Lies in dem Fall neu ein.
- Auch eine große Datei (über 20.000 Zeilen) ist in rund einer Sekunde neu eingelesen, die App bleibt dabei bedienbar.

## 5. Tab 2: Timestamps

![Tab Timestamps](images/03_timestamps.png)

Hier siehst du alle erkannten Clips.

- **Tabelle oben**: jeder Clip mit Video, Start, Ende, Dauer, Kommentar und Quelle (Notizdatei). Die Spalte **Zeile** zeigt, in welcher Zeile deiner Notiz der Clip steht.
- **Nur Clips zu geladenen Videos** (standardmäßig an): Die Tabelle zeigt nur Clips aus Abschnitten, denen in Tab 3 ein Video zugeordnet ist. Oben steht, wie viele ausgeblendet sind. Hast du noch kein Video hinzugefügt, siehst du alle Clips. Haken weg, dann siehst du immer alles.
- **Videos abwechselnd hinterlegt**: Alle Clips eines Videos haben denselben Hintergrund, das nächste Video ist etwas heller bzw. dunkler. So siehst du sofort, wo ein Video aufhört. Das klappt im hellen und im dunklen Windows-Design.
- **Spalten anpassen**: Zieh einen Spaltenkopf mit der Maus an eine andere Stelle. **Rechtsklick** auf die Spaltenköpfe blendet Spalten ein oder aus, dort gibt es auch **Standard-Spalten wiederherstellen**. „Quelle“ steht standardmäßig ganz hinten. Die App merkt sich deine Spalten für den nächsten Start.
- **Rot**: Der Clip ist fehlerhaft und wird nicht geschnitten. Die Spalte **Hinweis** sagt dir warum.
- **Gelb**: Achte drauf. Der Clip wird geschnitten, aber es gibt eine Warnung.
- **Farbig unterlegte Wörter im Kommentar** sind deine eigenen Anmerkungen: **orange** = kürzen (`vllt kürzer`, `schnibbeln`, `trimmen` …), **türkis** = andere Zeit (`vllt erst ab 17:32`, `nur bis 25:03`), **rosa** = Teil einer Reihe (`part 1`, `Teil 2`). Die Clips bleiben immer in der Reihenfolge deiner Notizen.
- **Tabelle unten**: alle Probleme mit einem **Vorschlag**, z. B. `12:75 → 12:57`.
- **Ende vor dem Start** (z. B. `12:30  12:05`): Meist ist das Ende um eine Ziffer falsch und soll etwas später sein. Die App schlägt deshalb zuerst vor, eine Ziffer des Endes um 1 zu erhöhen (`12:05 → 13:05` = eine Minute später, oder 10 Sekunden später), danach Zahlendreher. Gibt es mehrere Vorschläge, wählst du sie in der Spalte **Vorschlag** aus.

**Korrigieren:**

- Wähle eine Zeile unten aus und klicke auf **Vorschlag übernehmen**, oder nimm **Alle Vorschläge übernehmen**.
- Die Korrektur ändert erst einmal nur die App. Deine Datei bleibt, bis du auf **Korrekturen in Notizdatei speichern (mit Sicherungskopie)** klickst.
- Beim Speichern legt die App eine Sicherungskopie neben deine Notiz (`…backup-Datum-Uhrzeit.txt`). Du kannst also nichts verlieren.

Mit der Checkbox **Nur Clips mit Problemen zeigen** siehst du nur die fehlerhaften Stellen.

**Neue Clips (grün):**

![Neue Clips grün markiert](images/07_neue_clips.png)

Die App merkt sich, welche Clips sie schon kennt. Clips, die seit dem letzten Start der App neu in deine Notizen gekommen sind, werden **grün** markiert und haben in der Spalte **Neu** den Eintrag „neu“. Oben steht, wie viele es sind.

- **Nur neue Clips zeigen** blendet alles andere aus.
- **Alle als gesehen markieren** nimmt die grüne Markierung sofort weg.
- Ein Clip zählt als bekannt, wenn Video, Start und Ende gleich sind. Leerzeilen, verschobene Abschnitte oder ein geänderter Kommentar machen ihn nicht neu. Änderst du Start oder Ende, gilt er als neu.
- Beim allerersten Start ist noch nichts grün, weil die App noch nichts kennt.
- Innerhalb eines Laufs bleibt die Markierung, auch wenn du neu einliest. Erst beim nächsten Start gelten die Clips als bekannt.

## 6. Tab 3: Zuordnung

![Tab Zuordnung](images/04_zuordnung.png)

Hier sieht man, welches Video zu welcher Notizgruppe gehört.

- **Grün oder weiß**: Die App hat eine passende Gruppe gefunden. Der Name ähnelt dem Video, und die Länge passt.
- **Gelb**: Es passen mehrere Gruppen. Wähle im Dropdown die richtige aus.
- **Rot**: Keine Gruppe passt. Das Video wird nicht geschnitten, bis du eine Gruppe wählst oder es so lässt.
- **Dropdown „Notiz-Gruppe“**: Hier kannst du die Zuordnung selbst ändern. Deine Wahl bleibt auch nach einem erneuten Einlesen erhalten.
- **Doppelklick** auf ein Video öffnet es im Player (Tab 4).
- **Spalte „Clips“**: zeigt z. B. `12  (3 neu)`, wenn neue Clips dabei sind (grün).

## 7. Tab 4: Player

![Tab Player](images/05_player.png)

Hier kannst du dir die Stellen ansehen und prüfen, ob alles stimmt und vollständig ist. Zum Ändern (Zeiten korrigieren, neue Clips eintragen, „Vielleicht“-Clips sortieren) schaltest du erst **Bearbeiten** ein.

**Ansehen ist der Standard.** Solange oben rechts der Haken **Bearbeiten (Strg+E)** fehlt, kannst du nichts versehentlich ändern: Die Bearbeiten-Knöpfe sind ausgeblendet, die Ränder in der Zeitleiste lassen sich nicht ziehen und die Bearbeitungstasten (Shift/Strg+Pfeile, I, O, J, N, Strg+Z) tun nichts. Abspielen, Spulen, Zoomen und Springen gehen immer.

**Von Clip zu Clip springen:** **Nächster Clip ▶** (Taste **Bild↓** oder **↓**) springt an den Start des nächsten Clips, **◀ Vorheriger Clip** (Taste **Bild↑** oder **↑**) an den Clip vor dem aktuellen. **↺ Clip von vorn** (Taste **R**) zeigt den aktuellen Clip noch einmal von Anfang an. Auch ein Klick oder die Pfeiltasten in der Clipliste rechts springen zum Clip.

**Clipende:** Ist ein Clip beim Abspielen zu Ende, erscheint über der Zeitleiste ein gelber Hinweis „Clip 3 ist zu Ende“. Mit **Am Clipende anhalten** (Standard: an) bleibt das Video dort stehen: weiter mit der Leertaste, nächster Clip mit Bild↓, noch mal mit R. Ohne Haken läuft das Video weiter und der Hinweis verschwindet nach kurzer Zeit.

- **Video**: Wähle oben das Video aus.
- **Tonspur**: Nur wichtig, falls eine Aufnahme mehrere Tonspuren hat.
- **Abspielen, −10 s, −2 s, +2 s, +10 s**: Steuerung.
- **Zeitleiste**: Die Clips der Notiz als farbige Balken. Blau = Clip, gelb = vielleicht, rot = Problem, grau = aussortiert. Der ausgewählte Clip hat einen dunklen Rahmen.

**Alles, was du im Bearbeiten-Modus änderst, steht sofort in deiner Notizdatei.** Beim ersten Ändern legt die App eine Sicherungskopie daneben (`…backup-Datum-Uhrzeit.txt`), eine pro Sitzung. Mit **Rückgängig (Strg+Z)** nimmst du Änderungen Schritt für Schritt zurück. Hast du die Notizdatei inzwischen in einem anderen Programm geändert, speichert die App nichts und bittet dich, in Tab 1 neu einzulesen.

### Clip-Zeiten korrigieren

![Clip bearbeiten](images/08_player_bearbeiten.png)

1. Schalte **Bearbeiten** ein (Strg+E) und wähle den Clip in der Liste rechts oder in der Zeitleiste aus.
2. Ändere Start oder Ende auf eine dieser Arten:
   - **Ziehen**: Fass den linken oder rechten Rand des Balkens in der Zeitleiste und zieh ihn. Das Video springt beim Ziehen mit, damit du die Stelle siehst.
   - **Tasten**: **Shift+←/→** verschiebt den Start um 1 Sekunde, **Strg+←/→** das Ende.
   - **Abspielposition übernehmen**: Video an die richtige Stelle bringen und **Start hierher (Shift+I)** bzw. **Ende hierher (Shift+O)** drücken.
3. **Zoom**: **Z** zoomt auf den ausgewählten Clip, das **Mausrad** zoomt an der Mausposition, **Shift+Z** zeigt wieder alles. Im Zoom kannst du Ränder sekundengenau ziehen.

Dabei bleibt deine Zeile so, wie du sie geschrieben hast: `~`, Klammern, Tabs und Kommentar werden nicht angefasst, nur die Zeit ändert sich.

### Anmerkungen wie „vllt erst ab 17:32“

![Anmerkungen im Player](images/17_anmerkungen.png)

Unter der Zeitleiste steht die Anmerkung des ausgewählten Clips. Nennt sie eine Zeit innerhalb des Clips, ist die Stelle auf der Zeitleiste türkis markiert, und der Teil, der wegfallen würde, ist schraffiert. Ein Klick auf die Marke springt dorthin (bei sehr schmalen Clips vorher mit **Z** heranzoomen).

- **▶ Ab 17:32 ansehen** spielt ab dieser Stelle und ändert nichts. Bei „nur bis …“ startet das Video 3 Sekunden vorher.
- **Clip ab 17:32 beginnen** (bei „nur bis …“: **Clip bei … enden**) übernimmt den Schnitt in deine Notizdatei. Das geht nur, wenn **Bearbeiten** an ist (Strg+E). **Strg+Z** nimmt es zurück.

Clips mit „vllt kürzer“ oder „schnibbeln“ haben auf der Zeitleiste eine orange Kante, „part 1“ und „Teil 2“ ein rosa Schild.

### Neuen Clip eintragen

1. Schalte **Bearbeiten** ein (Strg+E) und spiel das Video ab. An der Stelle, an der der Clip beginnen soll, drückst du **I**. Die Zeitleiste zeigt den Bereich grün.
2. An der Endstelle drückst du **O**.
3. Gib einen Kommentar ein (darf leer bleiben) und bestätige mit Enter.

Die App schreibt eine neue Zeile in den Abschnitt des Videos, zeitlich passend einsortiert. **Esc** bricht ab, bevor du O drückst. Das geht nur, wenn dem Video in Tab 3 eine Notiz-Gruppe zugeordnet ist.

### Bild-Zoom auf Chat, Killfeed und Minimap

Steht im Kommentar eines Clips das Wort `chat`, `killfeed`, `minimap` (oder `radar`) oder `voicechat`, fährt das Bild beim Schneiden weich an diesen Bereich heran und wieder zurück. Beispiel: `12:30  12:45  chat eskaliert`. Groß- und Kleinschreibung ist egal.

![Player mit Bild-Zoom](images/15_player_zoom.png)

**Wann beginnt der Zoom?** Bei Chat, Killfeed und Voicechat sucht die App im Clip die erste neue Zeile und zoomt kurz davor heran. Das passiert im Hintergrund, solange steht in der Zeile **Bild-Zoom** „sucht Beginn …“. Findet sie nichts, und immer bei der Minimap, beginnt der Zoom am Start des Clips.

**Wie lange?** Normal 3 Sekunden. Eine andere Dauer schreibst du einfach dazu: `killfeed 5s`.

**Verschieben:** Der Zoom liegt als lila Streifen in der Zeitleiste. Streifen ziehen verschiebt ihn, an den Enden ziehen ändert die Länge. **Bearbeiten** muss dafür nicht an sein. Mit dem Mausrad kannst du die Zeitleiste vorher vergrößern.

Genauer geht es in der Zeile **Bild-Zoom** unter der Zeitleiste (rechts erst den Clip auswählen):

- **Zoom beginnt hier**: setzt den Beginn auf die aktuelle Stelle im Video. Oder die Sekunden ab Clip-Start eintippen.
- **Dauer**: wie lange der Zoom dauert, Heran- und Wegfahren eingerechnet.
- **Vorschau**: zeigt den Zoom so, wie er im geschnittenen Clip aussieht. Der Player selbst zeigt das Bild immer ohne Zoom.
- **Auswahlliste**: anderer Bereich oder **Kein Zoom**. So bekommt auch ein Clip ohne Stichwort einen Zoom.
- **+ Zoom**: noch ein Zoom im selben Clip, an der aktuellen Stelle.
- **Automatisch**: eigene Einstellung verwerfen, es gilt wieder der Kommentar.

Die Einstellungen merkt sich die App, deine Notizdatei wird dafür nicht geändert.

**Bereiche einstellen:** Die Vorgaben passen zum normalen CS2-HUD in 16:9. Liegt bei dir etwas woanders (anderes Seitenverhältnis, verschobenes oder größeres HUD), spring im Video an eine Stelle, an der man es gut sieht, und klicke auf **Bereiche …**.

![Zoom-Bereiche](images/16_zoom_bereiche.png)

Links den Bereich wählen und das gelbe Rechteck an die richtige Stelle ziehen (Ecken = Größe, außerhalb ziehen = neu zeichnen). Der helle Ausschnitt ist das, was im Video zu sehen sein wird. Im gelben Rechteck sucht die App auch nach neuen Zeilen, es sollte also genau um Chat oder Killfeed liegen. Hier änderst du auch die Wörter, die den Zoom auslösen, und die Standarddauer. Ohne den Haken **Beginn automatisch suchen** startet jeder Zoom am Clip-Start. **Neuer Bereich …** legt eigene an, z. B. für den Punktestand.

### „Vielleicht“-Clips sichten

![Sichten](images/07_sichten.png)

Klicke auf **„Vielleicht“-Clips sichten**. Die App springt nacheinander zu jedem Clip in eckigen Klammern `[ ]`, auch über mehrere Videos, und spielt ihn ab 2 Sekunden davor ab. Weil J und N die Notiz ändern, schaltet das Sichten **Bearbeiten** automatisch ein (steht kurz in der Statuszeile).

| Taste | Bedeutung | Was in der Notiz passiert |
|---|---|---|
| **J** | Ja, behalten | Die Klammern kommen weg: `[3:10  3:25]` wird `3:10  3:25`. Der Clip ist jetzt ein normaler Clip. |
| **N** | Nein, aussortieren | Ein `x` kommt davor: `x[3:10  3:25]`. Der Clip wird nie geschnitten, bleibt aber in der Notiz lesbar. |
| **S** | Später | Nichts ändert sich. Der Clip kommt beim nächsten Sichten wieder. |
| **Strg+Z** | Rückgängig | Die letzte Entscheidung wird zurückgenommen und der Clip erneut gezeigt. |

Videos mit Stern werden beim Sichten übersprungen, außer der Haken **Videos mit Stern einbeziehen** ist gesetzt.

### Alle Tastenkürzel

Die Übersicht gibt es auch in der App: Menü **Hilfe → Tastenkürzel …** oder Taste **F1**.

![Tastenkürzel](images/12_tastenkuerzel.png)

| Bereich | Taste | Wirkung |
|---|---|---|
| Überall | `F1` | Diese Übersicht der Tastenkürzel |
| Tab Timestamps | `F2` | Ausgewählte Notizzeile bearbeiten |
| Tab Timestamps | `Doppelklick` | Clip oder Problem im Player zeigen |
| Player | `Leertaste` | Abspielen / Pause |
| Player | `← / →` | 2 Sekunden zurück / vor |
| Player | `Bild↓ oder ↓` | Nächster Clip |
| Player | `Bild↑ oder ↑` | Vorheriger Clip (der vor dem aktuellen) |
| Player | `R` | Aktuellen Clip von vorn abspielen |
| Player | `Z` | Zeitleiste auf den ausgewählten Clip zoomen |
| Player | `Shift+Z` | Zoom zurücksetzen (ganzes Video) |
| Player | `Mausrad auf der Zeitleiste` | Zoomen |
| Player | `Strg+E` | Bearbeiten ein/aus (Edit-Modus, Standard: aus) |
| Player | `Shift+← / Shift+→` | Start des Clips 1 s früher / später (nur mit „Bearbeiten“) |
| Player | `Strg+← / Strg+→` | Ende des Clips 1 s früher / später (nur mit „Bearbeiten“) |
| Player | `Shift+I / Shift+O` | Start / Ende des Clips auf die aktuelle Stelle setzen (nur mit „Bearbeiten“) |
| Player | `I, dann O` | Neuen Clip eintragen: Start merken, Ende setzen und speichern (nur mit „Bearbeiten“) |
| Player | `Esc` | Neuen Clip abbrechen |
| Player | `Strg+Z oder Rücktaste` | Letzte Änderung rückgängig (nur mit „Bearbeiten“) |
| Player (Vielleicht-Clips sichten) | `J` | Ja, behalten (nur mit „Bearbeiten“) |
| Player (Vielleicht-Clips sichten) | `N` | Nein, aussortieren (nur mit „Bearbeiten“) |
| Player (Vielleicht-Clips sichten) | `S` | Später entscheiden |

## 8. Tab 5: Schneiden

![Tab Schneiden](images/06_schneiden.png)

- **Puffer vor/nach jedem Clip**: Standard 1 Sekunde. So beginnt und endet der Clip nicht abrupt.
- **Puffer bei ungefähren Zeiten (~)**: Standard 3 Sekunden.
- **Immer framegenau schneiden**: Normalerweise aus lassen. Die App kopiert Clips dann blitzschnell und ohne Qualitätsverlust. Weil ein kopierter Clip nur an einem Keyframe beginnen kann, prüft sie bei jedem Clip, wie weit der letzte Keyframe vor dem Start liegt. Ist das höchstens 1 Sekunde, wird kopiert (der Clip beginnt dann bis zu 1 s früher). Liegt er weiter weg, entscheidet die nächste Einstellung. Mit Haken wird jeder Clip framegenau neu kodiert.
- **Wenn kein Keyframe am Start liegt**:
  - **Neu kodieren** (Standard): Nur dieser Clip wird neu kodiert und beginnt genau am Start (mit der Grafikkarte, wenn möglich). Die Qualität ist hoch eingestellt, so dass man praktisch keinen Unterschied zum Original sieht.
  - **Ab dem nächsten Keyframe kopieren**: Der Clip bleibt verlustfrei, beginnt aber erst am nächsten Keyframe *nach* dem Start, also etwas später (bei OBS-Standardeinstellungen bis zu 8 Sekunden). Der Puffer fängt einen Teil davon ab. Liegt kein Keyframe mehr im Clip, wird er doch neu kodiert.
- **Schneller kodieren (etwas schlechtere Bildqualität)**: Gilt für alle neu kodierten Clips. Spart Zeit, vor allem ohne Grafikkarte, die Clips sehen aber etwas schlechter aus. Ohne Haken wird in hoher Qualität kodiert.

  Im Protokoll steht bei jedem Clip, was passiert ist, z. B. „neu kodiert, damit der Clip genau am Start beginnt – beim reinen Kopieren hätte er 2.5 s zu früh angefangen“ oder „verlustfrei kopiert, beginnt 1.7 s später (ab dem nächsten Keyframe)“.
- Tipp für OBS: Unter *Einstellungen → Ausgabe → Aufnahme* das **Keyframe-Intervall auf 1 oder 2 s** stellen (statt 0 = automatisch, das sind oft 4 bis 8 Sekunden). Dann kann fast jeder Clip kopiert werden und das Schneiden geht viel schneller. Das wirkt nur auf neue Aufnahmen; bei alten Aufnahmen lassen sich keine Keyframes verlustfrei nachträglich einfügen.
- **„Vielleicht“-Clips [ ] mitschneiden**: Standardmäßig an. Sie liegen im selben Ordner wie die anderen Clips, mit `vielleicht` hinter der Startzeit im Namen, z. B. `cs2_045_00-12-30_vielleicht_ace.mkv`. So bleibt die zeitliche Reihenfolge erhalten.
  - **„Vielleicht“-Clips stattdessen in eigenen Unterordner**: Wer sie lieber getrennt haben will (wie vor Version 0.6.0), setzt diesen Haken. Schon geschnittene Clips erkennt die App in beiden Ablagen und schneidet sie nicht doppelt.
- **Bild-Zoom einrechnen**: Standardmäßig an. Zoomt auf Chat, Killfeed, Minimap oder Voicechat, siehe [Bild-Zoom](#bild-zoom-auf-chat-killfeed-und-minimap). Clips mit Zoom werden immer neu kodiert und beginnen genau am Start, das dauert länger als Kopieren. Die Aufnahme bleibt unverändert. Der Zoom gilt auch für Discord-Clips und Untertitel im Querformat, nicht für TikTok-Videos.
- **Zielordner**: Leer lassen, dann liegen die Clips im Ordner `clips` neben dem jeweiligen Video. Mit **Wählen …** kannst du einen anderen Ordner nehmen.

**Welche Clips geschnitten werden:** Die Liste unter den Einstellungen zeigt alle Clips der zugeordneten Videos. Angehakt = wird geschnitten. Standardmäßig sind alle noch nicht geschnittenen Clips angehakt.

- **Einzelne Clips schneiden:** Haken setzen oder wegnehmen, mit **Alle**, **Keine** und **Nur neue** geht es schneller. Oder im Tab **Timestamps** Clips markieren, Rechtsklick → **Nur diesen Clip schneiden …**. Die App wechselt hierher und hakt nur diese an.
- **Fertige Clips ausblenden** (Standard: an): Schon geschnittene Clips stehen nicht in der Liste, so bleibt sie übersichtlich. Haken weg, dann siehst du alle. Die Spalte **Erledigt** zeigt, was es zu einem Clip schon gibt: `geschnitten`, `Zeiten geändert`, `Discord`, `TikTok`, `Untertitel`.
- **Zeiten geändert:** Hast du bei einem schon geschnittenen Clip danach das Ende geändert, passt die Datei nicht mehr zur Notiz. Solche Clips sind gelb und bleiben immer in der Liste. Zeig mit der Maus darauf, um die alten und neuen Zeiten zu sehen. **Geänderte** hakt nur diese Clips an, dann **Schneiden starten**. Änderst du den Start, gilt der Clip als neu und wird ohnehin geschnitten (die alte Datei bleibt liegen).
- **Zoom geändert:** Genauso gelb markiert sind Clips, bei denen du nach dem Schneiden den Bild-Zoom geändert hast.
- **Noch einmal schneiden:** Hake einen schon geschnittenen Clip an (vorher „Fertige Clips ausblenden“ ausschalten). Beim Start fragt die App: **Überschreiben** ersetzt die alte Datei, **Als neue Fassung** lässt sie stehen und speichert die neue mit `_fassung2` (3, 4 …) im Namen. So kannst du z. B. beide Einstellungen von „Wenn kein Keyframe am Start liegt“ vergleichen.

Die Zeile über dem Knopf sagt dir, wie viele Clips geschnitten werden und wie viele ausgelassen wurden.

**Start:**

1. Klicke auf **Schneiden starten**.
2. Das Protokoll unten zeigt den Fortschritt.
3. **Abbrechen** stoppt den Vorgang. Fertige Clips bleiben erhalten.
4. Am Ende fragt die App, ob sie den Ordner mit den Clips öffnen soll. Der Knopf **Ordner öffnen** daneben geht jederzeit.

**Ausgabe:** Jeder Clip heißt `<Video>_<Startzeit>_<Kommentar>`, zum Beispiel `cs2_045_00-04-02_ace_auf_B.mkv`. Die Startzeit steht als Stunden-Minuten-Sekunden mit führenden Nullen im Namen. Sortiert nach Name liegen die Clips also genau in der Reihenfolge der Aufnahme, im Explorer und in VEGAS. Ein neu eingetragener Clip ändert die Namen der anderen nicht. Die App schreibt erst in eine temporäre Datei und benennt sie bei Erfolg um. Halb fertige Clips gibt es also nicht.

Vorhandene Clips werden nicht überschrieben, solange du das nicht ausdrücklich erlaubst (siehe „Noch einmal schneiden“). Clips mit `x` (aussortiert) werden nie geschnitten.

### Clips für Discord exportieren (klein zum Teilen)

Discord erlaubt ohne Nitro Dateien bis **20 MB**. Die App kann Clips zusätzlich als kleine MP4 speichern, die genau darunter bleibt und direkt im Chat abspielt.

- **Einzelne Clips:** Im Tab **Timestamps** einen oder mehrere Clips markieren und **Für Discord exportieren** klicken (oder Rechtsklick auf den Clip). Im **Player** gibt es dafür den Knopf **Clip für Discord exportieren** (für den rechts ausgewählten Clip). Der Clip wird direkt aus der Aufnahme komprimiert, vorher schneiden ist nicht nötig. Danach fragt die App, ob sie den Ordner öffnen soll, von dort einfach in Discord ziehen.
- **Alle Clips beim Schneiden:** Haken **Zusätzlich für Discord komprimieren** in Tab 5.
- **Höchstens … MB:** Standard 20 MB. Für Server mit Boost oder Nitro einfach höher stellen, für schnelleres Hochladen niedriger (z. B. 10 MB). Die Einstellung bleibt gespeichert.
- **Ablage:** `clips/<Video>/discord/<Clipname>.mp4`, auch für „Vielleicht“-Clips. Ist die Datei schon da, wird sie nicht neu erstellt.

Die App rechnet aus Länge und Zielgröße die Bitrate aus und wählt passend dazu die Auflösung: ein kurzer Clip bleibt in voller Auflösung mit 60 fps, längere werden auf 720p oder kleiner verkleinert, weil das bei wenig Bitrate besser aussieht als verwaschenes 1080p. Mehrere Tonspuren (z. B. Spiel und Mikro getrennt aus OBS) werden zusammengemischt, weil Discord nur eine abspielt. Bei 20 MB: bis etwa 40 s volle Auflösung, bis gut 1 Minute 720p mit 60 fps, danach kleiner; höchstens etwa 11 Minuten. Ist ein Clip zu lang, steht das mit der Höchstlänge im Protokoll.

### Clips für TikTok, YouTube Shorts und Reels (Hochformat)

Gameplay ist im Querformat (16:9), aufs Handy gehört Hochformat (9:16). Der TikTok-Editor macht daraus ein Hochformat-Video mit bunten Untertiteln, wie man sie von TikTok und CapCut kennt.

- **Öffnen:** Im Tab **Timestamps** einen Clip markieren und **Für TikTok …** klicken (oder Rechtsklick → **Für TikTok / Shorts bearbeiten …**). Im **Player** gibt es den Knopf **Für TikTok …** für den rechts ausgewählten Clip. Vorher schneiden ist nicht nötig.
- **Vorschau:** Links siehst du genau das Bild, das später exportiert wird. Mit dem Regler **Stelle** springst du im Clip herum.

![TikTok-Editor: Bildausschnitt](images/09_tiktok_ausschnitt.png)

**Reiter Bildausschnitt**
- **Zoom** stufenlos: ganz links das ganze Bild mit Balken oben und unten, in der Mitte (Standard) füllt das Bild die Höhe und wird links und rechts abgeschnitten, weiter rechts zoomst du noch näher heran. Die Knöpfe darunter springen auf übliche Werte.
- **Waagerecht / Senkrecht** verschiebt den Ausschnitt (z. B. nach links, wenn das Fadenkreuz-Geschehen links ist) bzw. das Bild zwischen den Balken.
- **Balken-Hintergrund:** schwarz, eigene Farbe oder das unscharfe Video (sieht auf TikTok oft schöner aus).

![TikTok-Editor: Untertitel](images/10_tiktok_untertitel.png)

**Reiter Untertitel**
- **Untertitel erzeugen:** Die App hört sich den Clip an und schreibt mit, Wort für Wort mit Zeiten. Das läuft komplett auf deinem PC, nichts wird hochgeladen. Beim ersten Mal lädt sie einmalig die Spracherkennung herunter (Modell **Genau** ca. 580 MB, **Schnell** ca. 195 MB) und fragt vorher. Danach geht es offline. Dauer: meist weniger als eine Minute pro Clip.
- **Mit Online-KI (Gemini, ChatGPT):** Wenn Whisper zu langsam ist oder zu viele Fehler macht. **1. Ton als MP3 speichern** legt den Ton des Clips als kleine MP3 in den tiktok-Ordner und öffnet ihn. **2. Auftrag (Prompt) kopieren** kopiert die Anweisung für die KI. Im Browser (am besten Gemini) die MP3 in den Chat ziehen, den Auftrag mit Strg+V einfügen und abschicken. Die komplette Antwort in das Feld **3.** einfügen und **4. Übernehmen** klicken. Achtung: Der Ton landet dabei beim KI-Anbieter.
- **Was ist Whisper?** Beim ersten Öffnen des Reiters erklärt die App einmal den Unterschied zwischen lokal und online. Der Knopf **?** zeigt die Erklärung wieder.
- **SRT/VTT importieren:** Wenn du schon Untertitel hast (z. B. aus CapCut). Passt die Datei zur ganzen Aufnahme, nimmt die App nur den Teil des Clips.
- **Korrigieren:** Doppelklick auf eine Zeile in der Liste und Text ändern. Bleibt die Wortzahl gleich, behalten die Wörter ihre genauen Zeiten. **Zeile löschen** entfernt eine Einblendung.
- Der Haken **Untertitel einblenden** schaltet sie für den Export an oder aus.

![TikTok-Editor: Stil](images/11_tiktok_stil.png)

**Reiter Stil**
- **Vorlage:** Gelb-Pop (Standard), Neon-Grün, Hormozi, TikTok-Farben, Kasten, Comic, Ein Wort, Karaoke, Schlicht.
- Alles ist einzeln einstellbar: Schrift, Größe, GROSSBUCHSTABEN, Art der Hervorhebung (aktuelles Wort farbig und größer, nur farbig, Karaoke, nur ein Wort, keine), Wörter pro Einblendung, Farben, Kontur, Schatten, Kasten und Position. Sobald du etwas änderst, steht die Vorlage auf „Eigener Stil“.
- Tipp: Bei TikTok liegen unten Name und Beschreibung und rechts die Knöpfe. Untertitel daher ins untere Drittel, aber nicht ganz nach unten.

**Exportieren:** **Als Hochformat-Video exportieren**. Ergebnis: `clips/<Video>/tiktok/<Clipname>.mp4` (1080x1920, H.264, Tonspuren zusammengemischt) und daneben `<Clipname>.srt`. Die Einstellungen merkt sich die App für den nächsten Clip.

### Untertitel im normalen Querformat

Damit bekommt ein Clip fertige Untertitel, ohne dass du sie im Schnittprogramm von Hand setzt. Größe, Bildrate und Tonspuren der Aufnahme bleiben erhalten.

- **Ein Clip:** Im Tab **Timestamps** den Clip markieren und **Untertitel …** klicken (oder Rechtsklick). Im **Player** gibt es denselben Knopf für den rechts ausgewählten Clip. Im Reiter **Untertitel** auf **Untertitel erzeugen** klicken, Text kurz durchlesen, Fehler per Doppelklick korrigieren und **Video mit Untertiteln exportieren**. Online-KI und SRT-Import gehen genauso wie beim TikTok-Editor (siehe oben).
- **Mehrere Clips auf einmal:** Im Tab **Timestamps** mehrere Clips markieren (Strg oder Shift) und **Untertitel …** klicken. Die App erkennt bei allen nacheinander die Sprache und schreibt die Videos im zuletzt eingestellten Stil. Clips ohne Sprache lässt sie aus. Danach kurz ansehen: Falsche Wörter korrigierst du am einzelnen Clip und exportierst ihn neu. Korrigierter Text bleibt auch bei einem weiteren Durchlauf erhalten.

![Untertitel im Querformat: Text](images/13_untertitel_text.png)

**Reiter Stil:** Vorlage **CS2 Standard** (Voreinstellung: Verdana, weiß mit schwarzem Umriss, Maße wie in den fertigen Folgen), **Klassisch** oder eine der bunten Vorlagen. **Kurz und zentriert** legt fest, wie groß kurze Texte in der Bildmitte sind, lange Texte nehmen die normale Größe und brechen um. Die Kontur wächst mit der Schrift mit. **Text springt beim Erscheinen kurz auf** ist bei CS2 Standard aus, der Text steht dann sofort da. Schrift, Größe, Fett, Kursiv, Buchstabenabstand, Farben, Kontur, Schatten, Kasten und Position sind einzeln einstellbar. Die Größe gilt bei 1080 Zeilen Bildhöhe und wird für andere Auflösungen umgerechnet. Hoch- und Querformat merken sich ihren Stil getrennt, der Text gilt für beide.

**Position:** Im Reiter **Stil** setzen die Knöpfe **Zentriert**, **Unten zentriert** und **Rechts (Voicechat)** alle Zeilen, der Regler darunter verschiebt sie stufenlos nach oben oder unten. Einzelne Zeilen setzt du im Reiter **Untertitel**: markieren und unten die **Position** wählen.

**Farbe für einzelne Zeilen** (auch im TikTok-Editor): Im Reiter **Untertitel** eine oder mehrere Zeilen markieren und unten die **Farbe** wählen: Weiß, KOBE (gelb/lila), Rot (Fail, Tod), Gold (Ace, Clutch), Hellblau (Mitspieler) oder Grün (Geld, Eco). **KOBE** steht riesig in der Bildmitte. Das Wort „Kobe“ erscheint wie in den Folgen in zwei Silben, erst **KO**, dann **BE** (dafür muss es allein in seiner Zeile stehen). Anderer Text in dieser Farbe füllt die Breite, bei allen anderen Farben bleiben Schrift, Größe und Position wie im Stil. **wie im Stil** nimmt die Farbe wieder weg. Soll der ganze Clip gelb-lila sein, nimm im Reiter **Stil** die Vorlage **Kobe (Gelb/Lila)**.

**Eigene Schrift** (auch im TikTok-Editor):
- **Schriftdatei laden …** nimmt eine TTF- oder OTF-Datei.
- **Installierte Schrift …** zeigt alle Schriften auf deinem PC mit Beispieltext und Suche.

Die App merkt sich eine Kopie der Schrift, sie steht danach mit dem Zusatz „(eigene)“ in der Liste.

![Untertitel im Querformat: Stil](images/14_untertitel_stil.png)

**Ablage:** `clips/<Video>/untertitel/<Clipname>.mp4` und daneben `<Clipname>.srt`.

### Autopilot: Rohschnitt der ganzen Folge

Der Knopf **Autopilot: ganze Folge …** baut aus deinen Aufnahmen einen kompletten Rohschnitt. Notizen, Aufnahmen und fertige Clips bleiben dabei unverändert, und gerendert wird erst, wenn du es sagst.

![Autopilot mit Zeitleiste](images/18_autopilot.png)

**So geht es:**

1. Videos in Tab 1 hinzufügen, Notizen sind hilfreich, aber nicht nötig.
2. In Tab 5 auf **Autopilot: ganze Folge …** klicken. Mit Notizen steht der erste Vorschlag nach wenigen Sekunden.
3. Nebenbei sucht der Autopilot in den Aufnahmen nach weiteren Szenen: eigene Kills und Tode im Killfeed und Stellen, an denen es laut wird. Das dauert je Stunde Aufnahme rund 10 Minuten, aber nur beim ersten Mal. Hast du bis dahin nichts geändert, baut er die Funde ein. Sonst bleibt dein Schnitt, wie er ist, und sie liegen im Reiter **Nicht verwendet**.
4. Ansehen, ändern und dann **Fertiges Video rendern …** oder **Für VEGAS speichern …**.

**Die Zeitleiste:** Blau sind Clips aus den Notizen, violett selbst gefundene Szenen, orange ist der Einstieg, grün ein Schnellvorlauf, grau sind Karten.

| Aktion | So geht es |
| --- | --- |
| Verschieben | Szene ziehen |
| Kürzen, verlängern | am Rand der Szene ziehen |
| Teilen | rote Linie setzen, dann `S` |
| Entfernen | `Entf`, der Clip landet unter „Nicht verwendet“ |
| Zurückholen | im Reiter „Nicht verwendet“ doppelt anklicken |
| Rückgängig, Wiederholen | `Strg+Z`, `Strg+Y` |
| Nächste, vorherige Szene | `Bild↓`, `Bild↑` |
| Vergrößern | `Strg` + Mausrad |

**Wie sicher ist das?** Im Reiter **Szene** steht zu jeder Szene, was der Autopilot gemacht hat: ✓ sicher, ~ wahrscheinlich, ? geraten. Mit dem Haken davor schaltest du jeden Eingriff einzeln ab oder an, zum Beispiel einen Zoom, das Raffen von Stille oder den verschobenen Anfang. Geratenes ist von Anfang an aus, unsichere Funde liegen unter „Nicht verwendet“.

**Untertitel:** Unten im Reiter **Szene** unter **Untertitel** auf **Sprache erkennen** klicken. Beim ersten Mal lädt die App dafür die Spracherkennung herunter, danach läuft alles auf deinem PC. Den Text bitte gegenlesen, ein Doppelklick ändert ihn.

**Vorgaben:** Im Reiter **Vorgaben** stellst du Ziellänge, Schnitttempo, Titel, Logo, Endkarte und die Suche nach Szenen ein. **Neu planen** baut den Rohschnitt damit neu, `Strg+Z` holt den alten zurück. Reicht die Ziellänge nicht für alles, gehen Clips aus den Notizen vor.

**Was er nicht kann:** Er erkennt, dass etwas passiert, aber nicht, ob es lustig ist. Kills und Assists sehen im Killfeed gleich aus, und die rote Blende nach einem Tod kann auch vom Mitspieler stammen, dem man gerade zuschaut. Findet er zu wenig, prüfe zuerst den Bereich „Killfeed“ unter [Zoom-Bereiche](#bild-zoom-auf-chat-killfeed-und-minimap).

**In VEGAS Pro:** Das Paket enthält ein Skript und die Texte als Bilder. In VEGAS **Extras > Skripterstellung > Skript ausführen** wählen und `Folge_einfuegen.cs` öffnen. Das Skript ist noch nicht in VEGAS selbst erprobt, bitte zuerst mit einem leeren Projekt versuchen.

### Clips in VEGAS Pro importieren

Mit dem Haken **VEGAS-Importliste je Video anlegen** (Standard: an) legt die App nach dem Schneiden in jeden Clip-Ordner eine Liste:

- `cs2_045_vegas.txt`: alle sicheren Clips, in zeitlicher Reihenfolge direkt hintereinander.
- `cs2_045_vegas_mit_vielleicht.txt`: dasselbe, zusätzlich mit den „Vielleicht“-Clips (nur wenn es welche gibt).

**In VEGAS:** Neues Projekt öffnen, dann **Datei > Importieren > EDL-Textdatei (*.txt)** (englisch: *File > Import > EDL Text File*) und die Liste wählen. Die Clips liegen dann in der richtigen Reihenfolge auf der Zeitleiste, Bild und Ton getrennt in zwei Spuren.

**Ohne Schneiden:** Der Knopf **Nur VEGAS-Liste mit Originalvideos (ohne Schneiden)** legt `cs2_045_vegas_original.txt` an. Diese Liste verweist direkt auf die Aufnahme, mit Start und Länge jedes Clips (inklusive Puffer). VEGAS schneidet dann selbst und framegenau, und du sparst dir das Schneiden in der App.

Hinweise: Die Listen enthalten den vollständigen Pfad zu den Videos. Wenn du Clips oder Aufnahmen verschiebst, die Liste neu anlegen. VEGAS legt beim EDL-Import zunächst höchstens vier Tonspuren an, für diese Listen reicht eine.

## 9. Häufige Probleme

**„ffmpeg/ffprobe nicht gefunden“ in der Statusleiste**
Die Installation ist unvollständig. Installiere CS2 Clipper neu über die aktuelle Setup.exe aus den Releases.

**Setup meldet „Ordner … konnte nicht erstellt werden. Fehler 5: Zugriff verweigert“**
Das passiert nur mit Setups bis Version 0.7, wenn dort `C:\Program Files` als Ordner gewählt wurde. Ab 0.8 installiert das Setup selbst nach `C:\Program Files` und fragt dafür nach Administratorrechten. Einfach das aktuelle Setup nehmen.

**Ein Clip fehlt in der Ausgabe**
Schau in Tab 2 nach. Rote Zeilen werden nicht geschnitten. Die Spalte **Hinweis** sagt, was falsch ist.

**Ein Video ist rot in der Zuordnung**
Die Notiz hat keinen passenden Videonamen. Prüfe, ob der Name in der Notiz (`cs2_004:`) zum Dateinamen passt.

**Ein Clip liegt zu weit vorne oder hinten**
Korrigiere die Zeit im Player (Tab 4): Rand in der Zeitleiste ziehen oder Shift/Strg+Pfeiltasten. Ein kopierter Clip beginnt höchstens 1 Sekunde früher (Keyframe), framegenau kodierte Clips treffen Start und Ende auf das Bild genau. Mit **Ab dem nächsten Keyframe kopieren** beginnt ein Clip dagegen etwas später. Wenn du exakt geschnittene Clips brauchst, setze in Tab 5 den Haken bei **Immer framegenau schneiden**.

**„… wurde inzwischen außerhalb der App geändert“**
Du hast die Notizdatei in einem anderen Programm bearbeitet, während die App offen war. Die App überschreibt dann nichts. Klicke in Tab 1 auf **Einlesen und zuordnen** und mach die Änderung noch einmal.

**Die App hängt beim Einlesen großer Videos**
Lange Videos brauchen beim Lesen der Länge etwas Zeit. Warte, bis die Statusleiste fertig meldet.

**Ich will Clips aus einem Video mit Stern**
Setze den Haken bei **Videos mit Stern einbeziehen** in Tab 1 oder Tab 5 und lies neu ein.

## 10. Updates und gespeicherte Einstellungen

**Updates:** Beim Start fragt die App im Hintergrund bei GitHub nach, ob es eine neuere Version gibt. Wenn ja, steht unten rechts in der Statusleiste **Neue Version … verfügbar: Jetzt aktualisieren**. Ein Klick genügt:

1. Die App lädt das Update von GitHub herunter (Fortschritt im Fenster, abbrechen geht jederzeit).
2. Sie prüft die Prüfsumme der Datei. Stimmt sie nicht, wird nichts installiert.
3. Die App schließt sich, installiert die neue Version und startet von selbst wieder. Ungespeicherte Korrekturen speichert sie vorher.

Die App merkt selbst, wie sie installiert ist: Mit dem Setup installiert, nimmt sie die neue Setup.exe. Aus der ZIP entpackt, ersetzt sie die Dateien in ihrem Ordner. Deine Einstellungen bleiben in beiden Fällen erhalten. Klappt ein Update nicht, sagt die App das beim nächsten Start und läuft mit der alten Version weiter.

Weil die App in `C:\Program Files` liegt, fragt Windows beim Installieren nach Administratorrechten. Mit **Ja** bestätigen. Sagst du **Nein**, bleibt die alte Version, und die App meldet beim nächsten Start, dass das Update nicht installiert wurde.

Bis Version 0.7 lag die App im Benutzerordner (`AppData\Local\Programs\CS2 Clipper`). Das Setup ab 0.8 entfernt diese alte Installation von selbst.

Versionen bis 0.7 kennen das Ein-Klick-Update noch nicht. Dort lädt der Link die Setup.exe. Einfach starten, sie installiert über die alte Version drüber.

- Ohne Internet passiert nichts, die App startet ganz normal.
- Im Menü **Hilfe** kannst du **Beim Start nach Updates suchen** abschalten oder mit **Jetzt nach Updates suchen** selbst nachsehen.
- Unter **Hilfe** steht auch, welche Version du gerade hast.

**Letzte Sitzung:** Beim Beenden merkt sich die App, womit du gearbeitet hast: Videos, Notizdateien, Freitext, Zielordner, alle Optionen, deine Auswahl in Tab 3, die offene Seite sowie Größe und Position des Fensters. Beim nächsten Start ist alles wieder da und schon eingelesen.

- Gibt es eine Datei nicht mehr (verschoben, umbenannt, gelöscht), sagt dir die App das beim Start und lässt sie einfach weg. Den Rest lädt sie trotzdem.
- **Datei → Neue Sitzung (alles leeren)** fängt mit einer leeren App an.
- **Datei → Sitzung beim Beenden merken** schaltet das Merken aus.

**Wo die App Dinge speichert:** Einstellungen, die letzte Sitzung (`session.json`), die Liste der bekannten Clips und ein Protokoll (`cs2clipper.log`) liegen in `%APPDATA%\CS2Clipper` (am schnellsten über **Hilfe → Protokoll-Ordner öffnen**). Die Sitzung wird auch während der Arbeit alle 30 Sekunden gesichert. Meldet die App unten einen unerwarteten Fehler, stehen die Einzelheiten im Protokoll. Löschst du den Ordner, fängt die App wie beim ersten Start an. Deine Notizen und Videos sind davon nicht betroffen.

---

_Stand: Dezember 2026. Fehler oder Fragen? Schreib es einfach an Max._
