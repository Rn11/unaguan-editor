# Änderungen

Jede Version hat hier einen Abschnitt `## <Version>`. Der Text wird beim Release
automatisch als Release-Notiz auf GitHub übernommen. Bitte beim Erhöhen der
Version in `pyproject.toml` hier einen Abschnitt ergänzen (für Nutzer verständlich,
auf Deutsch). Fehlt er, erzeugt CI die Notiz aus den Commit-Titeln.

Der Abschnitt geht auch (gekürzt) als Nachricht in den Discord. Darum jeden Punkt so
schreiben, dass schon der **erste Satz** sagt, was neu oder anders ist und, wo nötig, kurz
wie es geht oder wo man es findet (z. B. „Im Player mit Strg+E …“). Wird die Nachricht zu
lang, bleibt von jedem Punkt nur der erste Satz übrig.

Noch nicht veröffentlichte Änderungen sammeln sich unter `## Unveröffentlicht` (CI ignoriert diesen
Abschnitt). Beim Erhöhen der Version wird die Überschrift durch die Versionsnummer ersetzt.

## 0.14.0

**Neu**
- **Video-Autopilot baut den Rohschnitt einer ganzen Folge:** Im Tab „Schneiden“ auf **Autopilot: ganze Folge …** klicken.
  Er legt Einstieg, Titel, Clips, Zwischenkarten und Endkarte auf eine Zeitleiste, setzt Zooms und Texte, passt Anfang
  und Ende an den Ton an und rafft lange Stille. Alles lässt sich mit Vorschau ändern, bevor etwas gerendert wird.
  Heraus kommt ein fertiges Video oder ein Paket für VEGAS Pro.
- **Der Autopilot findet auch Szenen, die nicht in den Notizen stehen:** Er sucht nebenbei in den Aufnahmen nach eigenen
  Kills und Toden im Killfeed und nach Stellen, an denen es laut wird. Das geht auch ganz ohne Notizen. Gefundenes ist auf
  der Zeitleiste violett, Unsicheres liegt im Reiter „Nicht verwendet“. Eine Stunde Aufnahme dauert einmalig rund
  10 Minuten, alles läuft nur auf deinem PC.
- **Zu jedem Eingriff steht dabei, wie sicher er ist:** ✓ sicher, ~ wahrscheinlich, ? geraten. Mit dem Haken davor lässt
  er sich einzeln abschalten. Geratenes ist von Anfang an aus.
- **Untertitel im Autopiloten:** Unter „Untertitel“ auf **Sprache erkennen** klicken und den Text danach gegenlesen.

**Behoben**
- **Die App beendet sich jetzt auch, wenn du sie noch während des Ladens schließt:** Vorher konnte sie unsichtbar im
  Hintergrund weiterlaufen und damit auch das nächste Update blockieren.

**Gut zu wissen**
- Das Paket für VEGAS Pro ist noch nicht in VEGAS selbst erprobt. Bitte erst mit einem leeren Projekt testen.

## 0.13.1

**Geändert**
- **KOBE sieht jetzt aus wie in den Folgen:** Erst „KO“, dann „BE“, jeweils fast bildfüllend in Gelb mit lila Umriss.
  Dafür die Zeile mit „Kobe“ markieren und unten die Farbe **KOBE** wählen. Das Wort muss allein in der Zeile stehen.
- **Untertitel in „CS2 Standard“ haben die Maße aus den fertigen Folgen:** Die Schrift ist etwas kleiner, der Umriss
  dünner, die untere Position sitzt tiefer, und der Text steht sofort da, statt kurz aufzuspringen. Wer die Vorlage
  unverändert nutzt, bekommt die neuen Werte automatisch. Ein eigener Stil bleibt, wie er ist.

**Behoben**
- **Nach einem Absturz oder Stromausfall ist die Sitzung wieder da:** Videos, Notizen, Zuordnung und Einstellungen
  werden jetzt alle 30 Sekunden gesichert, nicht mehr nur beim Beenden.
- **Beenden klappt immer:** Die App konnte beim Schließen abstürzen oder unsichtbar weiterlaufen, wenn gerade noch
  etwas im Hintergrund lief, z. B. die Prüfung eines Videos auf einem getrennten Netzlaufwerk.
- **Tasten im Player ändern immer den richtigen Clip:** Kam die Notizdatei von außen mit neuen Zeilen herein, war danach
  ein anderer Clip ausgewählt. Beim Sichten konnten J und N den falschen Clip treffen, wenn man zwischendurch einen
  neuen Clip eingetragen hatte.
- **Speichern funktioniert auch neben Nextcloud und Co.:** Setzt ein anderes Programm nur das Datum der Notizdatei neu,
  meldet die App nicht mehr „wurde geändert“.
- **Gesperrte Notizdatei wird nachgeholt:** Hält ein Editor oder Virenscanner die Datei beim automatischen Einlesen noch
  fest, versucht es die App kurz darauf erneut. Vorher ging die Änderung unter.
- **Weniger Speicherverbrauch bei langem Bearbeiten:** Rückgängig merkt sich nur noch die geänderten Zeilen. Bei sehr
  großen Notizdateien waren es vorher knapp 2 MB je Änderung.
- **Beschädigte Einstellungsdateien verhindern den Start nicht mehr**, und eine kurz gesperrte Datei löscht keine
  Einstellungen mehr. Eine beschädigte Datei bleibt als Kopie mit der Endung `.kaputt` erhalten.
- **Unerwartete Fehler stehen jetzt im Protokoll:** Die App meldet sie unten in der Statuszeile und läuft weiter. Das
  Protokoll öffnest du über **Hilfe → Protokoll-Ordner öffnen**.
- **Update hält schlechtes Internet aus:** Reißt die Verbindung beim Herunterladen ab, lädt CS2 Clipper an derselben Stelle weiter, statt von vorn zu beginnen. Ohne Internet, bei voller Festplatte oder wenn GitHub gestört ist, steht im Fenster jetzt auf Deutsch, was los ist.
- **Ein misslungenes Update macht nichts mehr kaputt:** Ist beim Aktualisieren eine Datei gesperrt oder das Setup bricht ab, bleibt die bisherige Version vollständig erhalten. Vorher konnten alte und neue Dateien gemischt liegen bleiben.
- **Noch offene Fenster:** Läuft CS2 Clipper ein zweites Mal, sagt das Update das vor dem Herunterladen. Beendet sich das Programm nicht, wird nichts ersetzt und kein zweites gestartet.
- **Aufgeräumte Installation:** Beim Aktualisieren verschwinden veraltete Programmdateien, und nach dem Deinstallieren bleibt kein Rest im Programmordner.
- **Eigene Dateien im alten Programmordner sind sicher:** Beim Umzug von einer Installation bis Version 0.7 löscht das Setup nur noch das Programm selbst, nicht mehr Videos oder Clips, die im selben Ordner liegen.
- **Update während der Arbeit:** Wurde während des Herunterladens ein Schnitt gestartet, fragt der CS2 Clipper vor dem Neustart nach, statt ihn abzubrechen.

## 0.13.0

**Neu**
- **Zoom startet von selbst zum richtigen Zeitpunkt:** Steht `killfeed`, `chat` oder `voicechat` im Kommentar, sucht
  die App im Clip die erste neue Zeile und zoomt kurz davor heran. Findet sie nichts, beginnt der Zoom wie bisher am
  Clip-Start. Abschalten lässt es sich im Player unter **Bereiche …**.
- **Zoom auf der Zeitleiste verschieben:** Im Player den lila Streifen ziehen, an den Enden änderst du die Länge.
- **Zoom-Dauer direkt in die Notiz schreiben:** Zum Beispiel `killfeed 5s` oder `chat 2,5s`.
- **Zoom vorher ansehen:** Im Player in der Zeile **Bild-Zoom** auf **Vorschau** klicken.
- **Neuer Zoom-Bereich Voicechat:** `voicechat` im Kommentar zoomt auf die Anzeige, wer gerade spricht.
- **Anmerkungen in den Timestamps farbig markiert:** „vllt kürzer“ oder „schnibbeln“ ist orange, „erst ab …“ und
  „nur bis …“ türkis, „part 1“ und „Teil 2“ rosa. Das gilt für die Tabellen, die Clipliste und die Zeitleiste im
  Player. Die Reihenfolge der Clips ändert sich nicht.
- **„vllt erst ab 17:32“ direkt im Player prüfen und schneiden:** Die Stelle ist auf der Zeitleiste markiert, unter dem
  Video stehen **▶ Ab 17:32 ansehen** und **Clip ab 17:32 beginnen**. Der zweite Knopf ändert den Start in der
  Notizdatei, geht nur mit **Bearbeiten** (Strg+E) und lässt sich mit Strg+Z zurücknehmen. Bei „nur bis …“ geht
  dasselbe mit dem Ende.
- **Neue Untertitel-Vorlage „CS2 Standard“ im Querformat:** Verdana, weiß mit schwarzem Umriss, kurze Texte in der
  Bildmitte doppelt so groß, lange Texte mit Zeilenumbruch. Sie ist jetzt die Voreinstellung. Wer schon einen Stil
  eingestellt hat, wählt sie im Reiter **Stil** unter **Vorlage**.
- **KOBE füllt jetzt groß die Bildmitte:** Verdana in Gelb mit violettem Umriss, die Größe passt sich dem Text an.
  Für eine einzelne Zeile markieren und als Farbe **KOBE** wählen, für den ganzen Clip die Vorlage nehmen.
- **Position der Untertitel per Klick:** Zentriert, unten zentriert oder rechts (für Voicechat), im Reiter **Stil** für
  alle Zeilen oder im Reiter **Untertitel** nur für die markierten.

**Verbessert**
- **Chat-Zoom sitzt jetzt richtig:** Der Bereich lag etwas zu hoch und ist an echten CS2-Aufnahmen neu vermessen.
  Bereiche, die du selbst verschoben hast, bleiben wie sie sind. Schon geschnittene Clips mit altem Zoom sind im Tab
  Schneiden als „Zoom geändert“ markiert.

**Schneller**
- **Viele Clips schneiden geht etwa doppelt so schnell,** wenn sie verlustfrei kopiert werden, weil jetzt zwei
  gleichzeitig laufen. Neu kodierte Clips kommen weiter nacheinander dran, sie lasten den PC schon allein aus.
- **Das Fenster ist beim Start sofort da,** die letzte Sitzung lädt danach. Vorher blieb der Bildschirm bei langen
  Notizdateien mehrere Sekunden leer.
- **Clip-Zeiten im Player ändern reagiert flotter** bei langen Notizdateien, weil unveränderte Zeilen nicht noch
  einmal ausgewertet werden. Auch Tabellen und die Liste im Tab Schneiden sind schneller fertig.

**Behoben**
- **Keine leeren Clips mehr:** Fehlt ein Abschnitt in der Aufnahme (OBS abgestürzt, Datei nur halb kopiert), meldet die
  App das jetzt als Fehler. Bisher entstand eine leere Datei, die als fertig galt. Ist nur ein Teil da, steht im
  Protokoll, wie viele Sekunden der Clip hat.
- **Abgebrochene OBS-Aufnahmen (MKV) lassen sich für Discord, TikTok und mit Untertiteln exportieren.** Bisher hieß es
  dort immer, der Abschnitt liege hinter dem Ende des Videos.
- **Aufnahmen im Format `.ts` verlieren keine Bilder mehr:** Am Anfang der Clips fehlte sonst alles bis zum nächsten
  Keyframe oder das Bild stand.
- **Videos mit ungerader Bildgröße** lassen sich framegenau schneiden und für Discord exportieren, hochkant gedrehte
  Handy-Videos behalten im Export ihr Seitenverhältnis.
- **Grafikkarte bleibt nach einem einzelnen Fehler aktiv:** Sie wird erst nach dem zweiten Ausfall bis zum Neustart
  übergangen. Ein voller Datenträger zählt nicht mehr als Ausfall, und der Export bricht dann sofort ab.
- **Lässt sich ein Clip nicht verlustfrei kopieren,** wird er im Standardmodus automatisch neu kodiert.
- **Hängt ffmpeg beim Kopieren** (z. B. Netzlaufwerk weg), wird es nach einem Zeitlimit beendet, statt ewig zu warten.
- **Gesperrte Dateien:** Eine in VEGAS geöffnete Importliste verhindert nicht mehr die übrigen Listen, und eine
  gesperrte SRT-Datei lässt den fertigen Export nicht mehr als fehlgeschlagen erscheinen.
- **Verständliche Fehlermeldungen beim TikTok- und Untertitel-Export** statt englischer ffmpeg-Ausgaben.

## 0.12.0

**Neu**
- **Einzelne Untertitel-Zeilen färben:** Im Reiter Untertitel Zeilen markieren und unten bei **Farbe der markierten
  Zeilen** auswählen. Zur Wahl stehen Weiß, Gelb/Lila (Kobe), Rot (Fail, Tod), Gold (Ace, Clutch), Hellblau
  (Mitspieler) und Grün (Geld, Eco). Schrift und Größe bleiben dabei gleich.
- **Neue Vorlage „Kobe (Gelb/Lila)“ für ganze Clips:** Im Untertitel- und im TikTok-Editor im Reiter **Stil** unter
  **Vorlage** auswählen.

## 0.11.0

**Neu**
- **Automatischer Zoom auf Chat, Killfeed und Minimap:** Steht `chat`, `killfeed` oder `minimap` im Kommentar eines
  Clips, fährt das Bild beim Schneiden für 3 Sekunden dorthin. Beginn und Dauer stellst du im Player in der Zeile
  **Bild-Zoom** ein. Abschalten lässt es sich im Tab Schneiden mit dem Haken **Bild-Zoom einrechnen**.
- **Zoom-Bereiche selbst festlegen:** Im Player auf **Bereiche …** klicken und das Rechteck auf dem eigenen Bild an
  die richtige Stelle ziehen. Dort lassen sich auch die auslösenden Wörter, die Standarddauer und eigene Bereiche einstellen.
- **Zoom nachträglich geändert?** Schon geschnittene Clips sind dann im Tab Schneiden gelb („Zoom geändert“), der Knopf
  **Geänderte** hakt sie zum Neuschneiden an.
- **Untertitel für normale Clips im Querformat:** Clip im Tab Timestamps oder im Player auswählen, **Untertitel …**
  klicken, Text automatisch erkennen lassen und exportieren. Größe, Bildrate und Tonspuren der Aufnahme bleiben
  erhalten. Das Video liegt im Ordner `untertitel`, daneben eine SRT-Datei.
- **Mehrere Clips auf einmal untertiteln:** Im Tab Timestamps mehrere Clips markieren und **Untertitel …** klicken.
  Alle bekommen den zuletzt eingestellten Stil, Clips ohne Sprache werden ausgelassen, korrigierter Text bleibt erhalten.
- **Eigene Schrift für Untertitel:** Im Reiter Stil mit **Schriftdatei laden …** (TTF/OTF) oder **Installierte
  Schrift …** auswählen, auch für TikTok-Videos. Dazu gibt es Fett, Kursiv und Buchstabenabstand.

## 0.10.0

**Neu**
- **Clips mit geänderten Zeiten sind im Tab Schneiden gelb markiert:** Änderst du bei einem schon
  geschnittenen Clip das Ende, steht dort „Zeiten geändert“, und der Knopf **Geänderte** hakt genau diese
  Clips zum Neuschneiden an. Die alten Zeiten zeigt die Spalte **Erledigt** beim Draufzeigen.
  Die App merkt sich die Zeiten ab dieser Version, frühere Änderungen erkennt sie nicht.

**Schneller**
- **Das Fenster friert nach dem Schneiden nicht mehr ein,** wenn schon viele Clips vorhanden sind. Die
  Clipdateien für die VEGAS-Liste werden jetzt im Hintergrund vermessen.
- **Schneiden startet schneller:** Für die Keyframe-Suche liest die App nur noch das nötige Stück der
  Aufnahme statt bis zu 40 Sekunden und mehr. Das hilft vor allem bei großen Aufnahmen auf Festplatten.
- **Viele Videos auf einmal hinzufügen geht deutlich schneller,** weil mehrere gleichzeitig geprüft werden.
- **Einlesen, Zuordnen und Bearbeiten im Player reagieren flotter** bei langen Notizdateien und vielen Videos.

**Behoben**
- **Zuordnung ging verloren,** wenn man im Player etwas geändert hatte und die Notizdatei danach in einem
  anderen Programm gespeichert wurde.
- **Alte Clip-Zeiten nach Bearbeiten im Player:** Wählte man danach im Tab Zuordnung eine Gruppe neu aus,
  galten wieder die alten Zeiten.
- **Player zeigt immer den aktuellen Stand,** auch nach Korrekturen im Tab Timestamps oder einer neuen
  Zuordnung. Vorher ließen sich Clips dann nicht mehr bearbeiten. Entfernte Videos gibt er wieder frei.
- **Freitext wird nicht mehr überschrieben,** wenn man nach dem Einlesen weitergeschrieben hat und dann
  einen Clip ändert. Die App bittet stattdessen, neu einzulesen.
- **Ungespeicherte Korrekturen bleiben erhalten,** wenn das Neu-Einlesen nicht klappt.
- **Kommt ein Videoname doppelt vor,** bleibt der von dir gewählte Abschnitt gewählt.
- **Clips aus FLV-, TS-, AVI- und WebM-Aufnahmen werden als fertig erkannt,** auch wenn sie neu kodiert
  werden mussten. Vorher wurden sie jedes Mal noch einmal geschnitten.
- **Discord-Export nach geändertem Clipende:** Die App erstellt die Datei neu, statt die alte als „schon
  vorhanden“ zu melden.
- **Liste im Tab Schneiden aktualisiert sich beim Öffnen,** z. B. wenn Clips im Explorer gelöscht wurden.
- **Ränder ziehen und Zeiten verschieben** kann einen Clip im Player nicht mehr umdrehen (Ende vor Start).
- **Untertitel von der Online-KI** werden auch ohne Leerzeilen oder Millisekunden richtig gelesen, und
  Geräusche wie „[leise Musik]“ landen nicht mehr als Text im Video.
- **Beenden während Videos geprüft werden oder ein TikTok-Export läuft** bricht sauber ab.
- **Der Tipp zum Keyframe-Intervall in OBS** erscheint nach dem Schneiden wieder im Protokoll.
- Ist die Zieldatei beim Schneiden in einem anderen Programm offen, kommt eine klare Meldung, und es
  bleiben keine halben Dateien liegen.
- Die Platzprüfung vor dem Schneiden zählt mehrere Zielordner auf demselben Laufwerk zusammen.

## 0.9.0

**Neu**
- **Clips für TikTok, YouTube Shorts und Reels:** Im Tab Timestamps einen Clip markieren und
  **Für TikTok …** klicken (auch per Rechtsklick oder im Player). Es öffnet sich ein Editor mit
  Live-Vorschau im Hochformat 9:16, der Export landet in `clips/<Video>/tiktok/`.
- **Zuschneiden oder Balken, stufenlos:** Standard ist Zuschneiden (das Bild füllt die Handy-Höhe).
  Mit dem Zoom-Regler geht es stufenlos bis zum ganzen Bild mit Balken oder weiter hinein, dazu
  Ausschnitt nach links/rechts und oben/unten verschieben. Balken schwarz, in eigener Farbe oder als
  unscharfes Video.
- **Bunte Untertitel wie bei TikTok/CapCut:** 9 Vorlagen (z. B. Gelb-Pop, Neon-Grün, Hormozi, Kasten,
  Comic, Ein Wort, Karaoke). Das gerade gesprochene Wort leuchtet farbig auf. Schrift, Größe, Farben,
  Kontur, Schatten, Kasten, Wörter pro Einblendung und Position sind frei einstellbar.
- **Untertitel automatisch erzeugen:** Knopf **Untertitel erzeugen** im Reiter Untertitel. Die
  Spracherkennung (whisper.cpp) läuft lokal auf dem PC, nichts wird hochgeladen. Beim ersten Mal lädt
  die App einmalig ca. 580 MB herunter. Fehler korrigiert man per Doppelklick in der Liste.
- **Untertitel mit Online-KI:** Ist der PC zu langsam oder Whisper zu ungenau, speichert die App den Ton
  als MP3 und kopiert einen fertigen Auftrag für Gemini oder ChatGPT. Die SRT-Antwort einfach einfügen.
  Beim ersten Mal erklärt die App kurz den Unterschied (Knopf „?“ zeigt es wieder).
- Alternativ eine fertige SRT- oder VTT-Datei importieren. Neben dem Video wird immer auch eine
  `.srt` gespeichert.
- **Einzelne Clips schneiden:** Im Tab Schneiden gibt es jetzt eine Liste aller Clips, nur angehakte
  werden geschnitten. Schon fertige sind ausgeblendet (Haken **Fertige Clips ausblenden**), die Spalte
  **Erledigt** zeigt, was es schon gibt (geschnitten, Discord, TikTok). Auch im Tab Timestamps per
  Rechtsklick **Nur diesen Clip schneiden …**.
- **Noch einmal schneiden:** Fertigen Clip anhaken, die App fragt **Überschreiben** oder **Als neue
  Fassung** (`_fassung2` im Namen). So lassen sich z. B. beide Keyframe-Einstellungen vergleichen.
- **Player hält am Clipende an:** Ein gelber Hinweis zeigt das Clipende, das Video bleibt stehen (Haken
  **Am Clipende anhalten**). Neu ist auch **↺ Clip von vorn** (Taste R).
- **Tastenkürzel-Übersicht:** Menü Hilfe → Tastenkürzel oder Taste **F1**.
- **Ordner öffnen:** Nach Schneiden, Discord-, TikTok- und VEGAS-Export fragt die App, ob sie den
  Ordner öffnen soll. Im Tab Schneiden gibt es dafür auch einen Knopf.

**Geändert**
- **Vorheriger Clip (Bild↑) springt zum Clip vor dem aktuellen**, nicht mehr an den Anfang des
  laufenden. Pfeil ↑/↓ und Klicks in der Clipliste springen ebenfalls direkt zum Clip.
- **Bessere Vorschläge bei „Ende vor dem Start“:** zuerst das Ende eine Minute oder 10 Sekunden später
  (eine Ziffer +1). „Start und Ende tauschen“ gibt es nicht mehr.
- **Videos hinzufügen merkt sich den Ordner,** auch bei Notizdateien.

## 0.8.0

**Neu**
- **Update mit einem Klick:** Gibt es eine neue Version, steht unten rechts „Jetzt aktualisieren“.
  Ein Klick lädt das Update von GitHub, prüft die Prüfsumme, schließt die App, installiert die
  neue Version und startet die App wieder. Windows fragt dabei einmal nach Administratorrechten,
  das bestätigst du einfach.
- Das klappt für beide Varianten: Mit dem Setup installiert, nimmt die App die neue Setup.exe.
  Aus der ZIP entpackt, ersetzt sie die Dateien in ihrem Ordner. Einstellungen bleiben erhalten.
- Ging ein Update schief (oder wurden die Administratorrechte abgelehnt), sagt die App das beim
  nächsten Start und läuft mit der alten Version weiter.

**Geändert**
- Das Setup installiert jetzt nach `C:\Program Files\CS2 Clipper`, für alle Benutzer. Dafür fragt
  Windows nach Administratorrechten. Damit ist auch der Fehler „Der Ordner C:\Program Files\CS2
  Clipper konnte nicht erstellt werden. Fehler 5: Zugriff verweigert“ behoben.
- Läuft die App noch, bittet das Setup darum, sie zu schließen, statt abzubrechen.

**Aufgeräumt**
- Die alte Installation aus früheren Versionen (im Benutzerordner unter
  `AppData\Local\Programs\CS2 Clipper`) entfernt das Setup von selbst, samt Startmenü-Eintrag.
  Deine Einstellungen bleiben erhalten.

Hinweis: Das Ein-Klick-Update gibt es ab dieser Version. Für das Update auf 0.8.0 selbst lädt die
alte App noch die Setup.exe. Einfach starten, sie installiert über die alte Version drüber.
## 0.7.0

**Neu**
- Clips für Discord exportieren: Einzelne Clips lassen sich zusätzlich als kleine MP4 speichern, die
  unter dem Discord-Limit ohne Nitro (20 MB) bleibt und direkt im Chat abspielt. Im Tab
  „Timestamps“ Clips markieren und „Für Discord exportieren“ klicken (oder Rechtsklick), im Player
  über „Clip für Discord exportieren“. Der Clip kommt direkt aus der Aufnahme, vorher schneiden ist
  nicht nötig. Danach öffnet sich der Ordner `clips/<Video>/discord`.
- In Tab 5 gibt es den Haken „Zusätzlich für Discord komprimieren“ für alle geschnittenen Clips und
  die Zielgröße (Standard 20 MB, z. B. 10 MB für schnelleres Hochladen).
- Die Auflösung passt sich der Länge an (kurze Clips in voller Auflösung mit 60 fps, lange in 720p
  oder kleiner), und mehrere Tonspuren werden zusammengemischt, damit in Discord Spiel und Stimme
  zu hören sind.

## 0.6.0

Umsetzung des Nutzer-Feedbacks zu 0.4.1.

**Neu**
- Player: Bearbeiten nur noch im **Edit-Modus** (Schalter „Bearbeiten“, Strg+E, standardmäßig aus).
  Ohne ihn lässt sich kein Clip versehentlich kürzen, verschieben oder aussortieren, und auch die
  Bearbeitungstasten sind aus. Beim Sichten der „Vielleicht“-Clips schaltet die App ihn selbst ein.
- Player: **Nächster Clip / Vorheriger Clip** als Knöpfe und mit den Tasten Bild↓ / Bild↑.
- Timestamps: Spalten lassen sich mit der Maus verschieben und per Rechtsklick ein- und ausblenden.
  „Quelle“ steht jetzt standardmäßig ganz hinten. Die Spalten werden für den nächsten Start gemerkt.

**Geändert**
- „Vielleicht“-Clips landen nicht mehr im Unterordner, sondern mit `vielleicht` im Dateinamen
  direkt zwischen den anderen Clips (z. B. `cs2_045_00-12-30_vielleicht_ace.mkv`), damit die
  zeitliche Reihenfolge erhalten bleibt. Der Unterordner geht weiter per Haken in Tab 5.
  Schon geschnittene Clips werden in beiden Ablagen erkannt und nicht doppelt geschnitten.
- Timestamps zeigt standardmäßig nur Clips zu Videos, die geladen und zugeordnet sind
  (abschaltbar). „Nur neue Clips zeigen“ zeigt so nur die neuen Clips der geladenen Videos.
- Timestamps: Die Clips jedes Videos sind abwechselnd hell und dunkler hinterlegt, damit man
  sofort sieht, wo ein Video aufhört (im hellen und im dunklen Design).

## 0.5.0

**Neu**
- Einstellung in Tab 5 „Wenn kein Keyframe am Start liegt“: Entweder wie bisher **neu kodieren**
  (Clip beginnt genau am Start) oder **ab dem nächsten Keyframe kopieren** (verlustfrei, der Clip
  beginnt dafür etwas später, nie früher).
- Neu kodierte Clips haben jetzt standardmäßig hohe Qualität (praktisch kein Unterschied zum
  Original). Mit dem Haken „Schneller kodieren“ geht es schneller, mit etwas schlechterem Bild.

**Verbessert**
- Die Meldung zu jedem Clip im Protokoll erklärt verständlicher, was passiert ist und warum
  (z. B. „neu kodiert, damit der Clip genau am Start beginnt …“).
- VEGAS-Importliste: Clips, die später beginnen, werden richtig eingesetzt. Außerdem misst die App
  jetzt an jeder vorhandenen Clipdatei, wie viel früher oder später sie beginnt. Vorher stimmte das
  nur direkt nach dem Schneiden.

## 0.4.2

**Behoben**
- Im dunklen Windows-Design war die Liste „Gefundene Probleme und Korrekturvorschläge“ kaum lesbar:
  Die gelben, roten und blauen Zeilen hatten weiße Schrift. Eingefärbte Zeilen haben jetzt immer
  dunkle Schrift, im hellen und im dunklen Design. Das gilt auch für die grün markierten neuen
  Clips, die Clip-Liste, die Zuordnung der Videos und die Videoliste.

## 0.4.1

Schnitte nachgemessen und genauer gemacht: Testvideos mit eingeblendeter Bildnummer und Piepsern
auf mehreren Tonspuren zeigen jetzt automatisch bei jedem Update, dass der richtige Abschnitt
geschnitten wird und der Ton passt (H.264 und HEVC, MKV und MP4, wie aus OBS).

**Verbessert**
- Neuer Standard beim Schneiden: Clips werden weiter blitzschnell kopiert. Liegt der letzte Keyframe
  aber mehr als 1 Sekunde vor dem Start, wird nur dieser Clip framegenau neu kodiert. Vorher konnte
  ein Clip bei OBS-Standardeinstellungen bis zu 8 Sekunden zu früh beginnen.
- Framegenau trifft Start und Ende jetzt aufs Bild genau, und der Ton liegt auch bei MKV-Aufnahmen
  exakt auf dem Bild (vorher etwa 13 ms versetzt und ein Bild zu kurz).
- Bei MKV-Aufnahmen begann ein kopierter Clip manchmal einen ganzen Keyframe-Abstand zu früh,
  obwohl genau am Start ein Keyframe lag. Behoben.
- Framegenau nutzt die Grafikkarte (NVIDIA, Intel, AMD), wenn möglich, und sonst den Prozessor.
- Nach dem Schneiden gibt es einen Tipp, wenn das Keyframe-Intervall in OBS sehr groß ist
  (Einstellung „1 oder 2 s“ macht das Schneiden viel schneller).
- VEGAS-Importliste: Kopierte Clips, die etwas früher am Keyframe beginnen, werden in VEGAS
  genau ab dem gewünschten Start eingesetzt und nicht mehr am Ende abgeschnitten.

## 0.4.0

**Neu**
- Clip-Zeiten im Player korrigieren: Rand des Clips in der Zeitleiste ziehen, mit
  Shift/Strg+Pfeiltasten um je eine Sekunde verschieben oder die Abspielposition übernehmen.
  Die Änderung steht sofort in der Notizdatei (Sicherungskopie beim ersten Ändern, Rückgängig mit Strg+Z).
- Neue Clips direkt beim Anschauen eintragen: I am Anfang, O am Ende drücken, Kommentar eingeben.
  Die Zeile landet zeitlich passend im Abschnitt des Videos.
- „Vielleicht“-Clips schnell sichten: Die App springt von Clip zu Clip, J behält ihn
  (Klammern weg), N sortiert ihn aus (`x` davor, wird nie geschnitten), S hebt ihn für später auf.
- VEGAS-Importliste: Nach dem Schneiden liegt je Video eine Liste im Clip-Ordner, die in VEGAS
  über „Datei > Importieren > EDL-Textdatei“ alle Clips der Reihe nach auf die Zeitleiste legt.
  Auf Wunsch auch ohne Schneiden direkt mit den Originalaufnahmen.
- Zeitleiste im Player lässt sich zoomen (Mausrad, Z für den ausgewählten Clip).

**Geändert**
- Clips heißen jetzt `<Video>_<hh-mm-ss>_<Kommentar>`, z. B. `cs2_045_00-04-02_ace_auf_B.mkv`.
  Nach Name sortiert stimmen sie mit der Reihenfolge der Aufnahme überein. Schon geschnittene
  Clips mit altem Namen werden beim nächsten Lauf einmal unter dem neuen Namen erzeugt.

**Behoben**
- Speichern der Notizdatei klappt jetzt auch, wenn Windows (Virenscanner, Indexdienst, Editor)
  die Datei kurz gesperrt hält: Die App versucht es dann einige Male erneut.

## 0.3.0

**Neu**
- Die App merkt sich die letzte Sitzung: Videos, Notizdateien, Freitext, Zielordner,
  alle Optionen, deine Auswahl in Tab 3, die offene Seite sowie Größe und Position des
  Fensters. Beim nächsten Start ist alles wieder da und eingelesen. Fehlt inzwischen eine
  Datei, sagt die App freundlich welche und lädt den Rest trotzdem.
- Neues Menü „Datei“ mit „Neue Sitzung (alles leeren)“ und „Sitzung beim Beenden merken“.
- Notizdateien werden automatisch neu eingelesen, sobald du sie in einem anderen
  Programm speicherst (abschaltbar in Tab 1). Auswahl, Scroll-Position und Player bleiben
  dabei, wo sie sind, und die App bleibt bedienbar. Bei rund 20.000 Zeilen dauert das
  etwa eine Sekunde. Speichern ohne Änderung oder Speichern durch die App selbst löst
  nichts aus. Ungespeicherte Korrekturen werden nie überschrieben.

## 0.2.1

Robuster bei kaputten Eingaben: Die App stürzt nicht mehr ab und verschluckt nichts still,
jeder Fehler erscheint auf Deutsch mit Lösungsvorschlag.

**Neu**
- Notizzeilen direkt in der App bearbeiten: Clip oder Problem auswählen, „Zeile bearbeiten …“ (oder F2).
- Doppelklick auf einen Clip oder ein Problem öffnet das Video im Player genau an dieser Stelle.
- Vor dem Schneiden prüft die App, ob der Zielordner beschreibbar ist und genug Platz hat.
- Beim Schneiden zeigt die Statuszeile die geschätzte Restzeit.

**Verbessert**
- Notizdateien, die als „Unicode“ (UTF-16) oder ANSI gespeichert sind, werden richtig gelesen
  und beim Speichern in derselben Kodierung geschrieben.
- Leere Notizdateien, Dateien ohne Clips oder versehentlich gewählte Videos/Bilder als Notiz werden gemeldet.
- Zeiten wie `1:5`, `1: 05`, `12;30` oder `100:00` werden gemeldet, mit Vorschlag zum Korrigieren.
- Doppelte Clip-Zeilen werden gemeldet und nur einmal geschnitten. Überschneidende Clips bekommen einen Hinweis.
- Kaputte Videos (0 Byte, abgebrochene Aufnahme, nur Ton) werden rot markiert und nicht geschnitten.
- Fehler beim Schneiden (Platte voll, keine Schreibrechte, Datei gesperrt) werden verständlich erklärt
  statt als englische ffmpeg-Meldung, und das Schneiden bleibt nicht mehr hängen.
- Speichern überschreibt keine Änderungen mehr, die inzwischen in einem anderen Editor gemacht wurden.

## 0.2.0

**Neu**
- Neue Clips seit dem letzten Start werden in Tab 2 grün markiert, mit Filter
  „Nur neue Clips zeigen“ und Knopf „Alle als gesehen markieren“. In Tab 3 steht pro
  Video, wie viele Clips neu sind. Verschobene Zeilen oder geänderte Kommentare
  zählen nicht als neu.
- Die App sucht beim Start im Hintergrund nach einer neuen Version und zeigt dann unten
  rechts einen Link zur neuen Setup.exe. Abschaltbar im neuen Menü „Hilfe“, dort auch
  „Jetzt nach Updates suchen“. Ohne Internet passiert einfach nichts.
- Protokolldatei `cs2clipper.log` in `%APPDATA%\CS2Clipper` für die Fehlersuche.

## 0.1.0

Erste richtig nutzbare Version, nach einem kompletten Testdurchlauf mit echten
Mengen (über 4.000 Clips in einer Notizdatei).

**Neu**
- Videos, Ordner und Notizdateien lassen sich per Drag & Drop ins Fenster ziehen.
- Bedienungsanleitung mit Screenshots (im Repo unter `docs/wiki/`).

**Verbessert**
- Freitext mit eigenem Videonamen (z. B. `aufnahme_abend:`) wird jetzt als Name erkannt.
  Kurze Notizen wie `ok:` bleiben Notizen.
- Steht derselbe Videoname in zwei Notizdateien, wird nicht mehr still überschrieben:
  Die App zeigt beide zur Auswahl (gelb) und sagt, in welchen Dateien er steht.
- Vorschläge für ein nicht zugeordnetes Video zeigen keine Gruppen mehr oben an,
  die schon zu einem anderen Video gehören.
- Deutlich schneller beim Einlesen und Zuordnen großer Notizdateien
  (rund 22.000 Zeilen in etwa 2,5 Sekunden).

## 0.0.2

Technisches Update, für Nutzer ändert sich nichts.

- Neue Versionen werden jetzt automatisch veröffentlicht, sobald sie fertig sind,
  inklusive Installer, ZIP und Discord-Nachricht.

## 0.0.1

Erste Testversion von CS2 Clipper.

**Funktionen**
- Videos (einzeln oder ganzer Ordner) und Timestamp-Notizen (Dateien oder Freitext) einlesen.
- Fehler in den Notizen finden, zum Beispiel Tippfehler im Namen, doppelte Namen,
  Ende vor Start oder Zahlendreher, jeweils mit Korrekturvorschlag. Korrekturen
  werden nur mit Sicherungskopie in die Notizdatei geschrieben.
- Videos automatisch den Notiz-Abschnitten zuordnen, über den Dateinamen oder
  die Videolänge. Unklare Fälle sind gelb markiert, fehlende rot.
- Eingebauter Player mit Tonspurwahl und einer Zeitleiste, auf der alle Clips
  markiert sind. Ein Klick springt zum Clip.
- Clips schneiden: verlustfrei mit allen Tonspuren oder framegenau, mit Puffer
  vor und nach dem Clip. Läuft im Hintergrund mit Fortschritt und Abbrechen.
  Schon vorhandene Clips werden übersprungen, Stern-Videos standardmäßig auch
  (per Schalter einbeziehbar).
- Übersicht als CSV, Listen für LosslessCut und eine Problemliste.

**Installation**
- `CS2Clipper-Setup-0.0.1.exe` installiert ohne Adminrechte. ffmpeg ist schon dabei.
