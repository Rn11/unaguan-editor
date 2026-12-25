# cs2clipper.core

GUI-freier Kern (reines Python, keine Qt-Importe). Die GUI nutzt nur diese API.

## Notizen (`notes.py`)

```python
doc = parse_file(path)            # oder parse_text(text)  -> NotesDoc
                                  # UTF-8/UTF-16/Windows-1252 werden erkannt und beim Speichern beibehalten.
                                  # Lesefehler: NotesFileError (OSError) mit deutscher Meldung.
doc.groups: list[VideoGroup]      # name, raw, note, star, line, clips, notes, duplicate, max_time, key, display_name
group.clips: list[Clip]           # nr, start, end (Sek.), start_appr/end_appr (~), optional ([ ]), marked (*),
                                  # comment, line, alt_start, alt_end, warnings, valid, duration, bad_time
doc.issues: list[Issue]           # line, video, severity (FEHLER/WARNUNG/HINWEIS), kind, message, source,
                                  # fix: Fix | None (bester Vorschlag), alternatives: list[Fix]
```

Videonamen: Überschriften wie `cs2_045:` (mit Ziffer) oder eine Zeile, die nur aus einem Namen mit `_`/`-` besteht (`aufnahme_abend:`). Gleicher Name in mehreren Notizquellen -> Zuordnung `CHOICE` mit Warnung.

`Issue.kind`: `name` (Tippfehler im Videonamen), `doppelt` (Name doppelt, Vorschlag aus Nachbarnummern),
`ende_vor_start` (Vorschläge zuerst: Ende um eine Ziffer später, dann Zahlendreher/Ziffer; kein Tausch mehr), `ungueltige_zeit` (z.B. 12:75),
`alt_ausserhalb` (Alternativzeit im Kommentar außerhalb des Clips), `lang` (> 10 Min),
`einzelzeit`, `unlesbare_zeit` (z.B. `12;30`), `ohne_name` (Clips vor dem ersten Videonamen).
Ungültige Clips (`clip.valid == False`) und doppelte Gruppen werden nie geschnitten.

Ändern der Notizdatei (nur mit Sicherungskopie):

```python
lines, rejected = apply_fixes(doc, [issue.fix, star_fix(doc, group, True)])
backup_path = save_lines_with_backup(doc, lines)   # <Name>.backup-YYYYMMDD-HHMMSS.txt daneben
```
Ein Fix greift nur, wenn die Zeile noch dem alten Text entspricht. BOM und Zeilenenden bleiben erhalten.
`save_lines_with_backup(doc, lines, backup=False)` schreibt ohne neue Sicherung (der Player sichert nur
einmal pro Sitzung). `reparse(doc, lines)` liest geänderte Zeilen neu ein und behält BOM, Zeilenende,
Kodierung und Änderungszeit (Schutz vor Überschreiben).

## Bearbeiten (`edit.py`)

```python
edit.clip_times_fix(doc, clip, start=None, end=None)  # Fix: nur die Zeit ersetzen, Format bleibt
edit.keep_fix(doc, clip)       # Sichten "ja": [ ] (und x) entfernen
edit.reject_fix(doc, clip)     # Sichten "nein": x davor -> clip.rejected, wird nie geschnitten
edit.unreject_fix(doc, clip)
lines, at = edit.insert_clip(doc, group, start, end, comment)  # neue Zeile, zeitlich einsortiert
```

## Werkzeuge (`tools.py`)

`find_tool("ffmpeg")` → `Path | None`: `CS2CLIPPER_TOOL_DIR`, `sys._MEIPASS` (+`bin/`), Ordner der exe (+`bin/`),
`<repo>/bin`, dann PATH. `require_tool(name)` wirft `ToolNotFound`. `probe(path)` → `ProbeInfo(duration,
audio_streams, video_codec)`, `probe_duration(path)`. Unter Windows ohne Konsolenfenster.

## Zuordnung (`matching.py`)

```python
videos = scan_videos([ordner_oder_dateien])   # list[VideoFile(path, duration)], Ordner "clips" ausgelassen
probe_all(videos)                             # Längen per ffprobe (blockierend -> Worker-Thread)
result = match(doc.groups, videos, include_starred=False)
for m in result.matches:                      # GroupMatch
    m.method      # NAME | PLAUSIBLE | CHOICE (Nutzer muss wählen) | NONE | MANUAL
    m.chosen      # VideoFile | None
    m.candidates  # list[Candidate(video, score 0..1, reasons, fits_length)], bester zuerst
    m.warnings    # z.B. Notizen länger als Video
    m.choose(video)                           # Nutzerwahl
result.unused_videos
suggest_groups_for_video(video, groups)       # umgekehrt: passende Gruppen zu einem Video
```

## Schneiden (`cutting.py`)

```python
opts = CutOptions(mode="auto", max_preroll=1.0, encoder="auto", buffer=1.0, buffer_approx=3.0, include_optional=True,
                  include_starred=False, overwrite=False, output_root=None)  # None -> <Videoordner>/clips
plan = plan(result.matches, opts)             # oder plan_group(group, video, opts, clips=None)
plan.jobs: list[CutJob]                       # source, output, start, duration, warnings
plan.skipped: list[Skipped]                   # reason: vorhanden/stern/vielleicht/aussortiert/ungueltig/doppelt/kein_video/nach_videoende
results = run_jobs(plan.jobs, opts=opts, progress=lambda i, n, res: ..., cancel=threading.Event())
```
Ausgabe: `clips/<Videoname>/<Videoname>_hh-mm-ss_kommentar.ext` (sortierbar, gleiche Namen bekommen `_2`), `[ ]`-Clips in `vielleicht/`. Es wird erst
in `*.teil.ext` geschrieben und bei Erfolg umbenannt, daher sind vorhandene Clips immer vollständig.

Modi: `auto` (Standard) kopiert (Stream-Copy, alle Tonspuren `-map 0:v:0 -map 0:a?`), außer der letzte
Keyframe liegt mehr als `max_preroll` s vor dem Start. Dann gilt `keyframe_fallback`: `reencode`
(Standard, framegenau kodieren) oder `next_keyframe` (ab dem nächsten Keyframe nach dem Start kopieren,
`preroll` wird negativ = beginnt so viel später; ohne Keyframe im Clip doch kodieren). Qualität:
Standard hoch (libx264 CRF 16/medium, NVENC CQ 17/p6, AAC 320k), `fast=True` schneller (CRF 21/superfast).
`clip_offset(job, ffprobe)` misst an einer fertigen Clipdatei, wie viel früher/später sie beginnt
(VEGAS-Liste aus neu geplanten Jobs).
`copy` kopiert immer, `accurate` (oder `accurate=True`, Endung .mp4) kodiert immer neu: H.264/AAC per
`-copyts` + `trim`/`atrim` auf absolute Zeitstempel, Encoder: erster funktionierender aus
NVENC/QSV/AMF, sonst libx264 (`CS2CLIPPER_ENCODER` erzwingt einen). `CutResult.accurate/note/preroll`
sagen, was passiert ist.

Nach dem Schneiden/Exportieren prüft `output_length` die Teildatei: ffmpeg meldet auch dann Erfolg, wenn der
Abschnitt in der Aufnahme fehlt. Ohne Bild gibt es den Fehler `errors.NO_PICTURE`, fehlt ein Teil, steht es in `note`.
`.ts` & Co. (`NO_KEYFRAME_SEEK`): ffmpeg springt dort nicht zum Keyframe, darum `decode_seek`. GPU-Ausfälle meldet
`gpu_failed` (ab dem zweiten bleibt es bei libx264). Fehlertexte: `errors.py`.

Gemessen in `tests/core/test_cut_accuracy.py` (Bilder mit eingebrannter Frame-Nummer, Piepser auf
mehreren Tonspuren, H.264/HEVC, MKV/MP4, GOP 2 s bis 250 Bilder): framegenau = Start/Ende exakt,
Ton zu Bild < 2 ms; Kopie = Start genau `preroll` früher (Keyframe), Ende +0..0,15 s, Ton < 2 ms;
`next_keyframe` = beginnt genau am nächsten Keyframe, nie früher als der Start.

## Discord-Export (`compress.py`)

```python
r = compress.compress(src, output=None, target_mb=20, start=None, duration=None, overwrite=False, cancel=None)
# -> CompressResult(ok, output, size, error, note, skipped); output=None -> <Ordner>/discord/<Name>.mp4
compress.choose_settings(VideoProps(...), target_mb) -> Settings(video_kbps, audio_kbps, height, fps)
```
H.264/AAC-MP4 (+faststart), Bitrate aus Zielgröße (94 % genutzt), Auflösung nach Bitrate (≥4,5 Mbit/s 1080p,
≥2 Mbit/s 720p, ≥0,9 540p, sonst 360p; nie hochskaliert), über 2 Mbit/s 60 fps, sonst 30. Mehrere Tonspuren
per `amix` gemischt. GPU-Encoder wie beim Schneiden, Rückfall libx264. Zu groß -> mit kleinerer Bitrate
wiederholen. Bewusst kein Zwei-Pass: ffmpeg 6.1 brach mit fps-Filter + Tonmischung im 2. Durchgang ab und hing.
`start`/`duration` komprimiert einen Abschnitt direkt aus der Aufnahme. GUI: `backend.discord_jobs/compress_job`,
Zielgröße in Einstellung `discord_mb`.

## TikTok / Hochformat (`tiktok.py`, `subtitles.py`, `whisper.py`)

```python
sets = tiktok.TikTokSettings(tiktok.Framing(zoom=1.0, pan_x=0, pan_y=0, background="schwarz"),
                             tiktok.PRESETS["Gelb-Pop"])
r = tiktok.export(src, out, words, sets, start=..., duration=..., encoder="auto", cancel=None)  # wirft nie
png = tiktok.preview_frame(src, t_src, t_sub, words, sets)      # exakt wie der Export
words = whisper.transcribe(src, start=..., duration=..., language="de", key="genau")  # lädt bei Bedarf
words = subtitles.words_from_srt(text);  cues = tiktok.cues_for(words, style)
```
`Framing.zoom`: 0 = ganzes Bild + Balken, 1 = füllt die Höhe (Standard), bis 2,5; dazwischen geometrisch
interpoliert. `geometry()` rechnet Ausschnitt im Quellbild + Platz im 1080x1920-Bild (erst crop, dann scale,
`pan_*` -1..1). Balken: `pad` (schwarz/Farbe) oder unscharfes Video (klein skaliert + boxblur).
Untertitel = ASS (PlayRes 1080x1920) mit einem Dialogue je Wort (aktuelles Wort per `\c`/`\fscx`), libass
über den ffmpeg-Filter `ass`. ffmpeg läuft im Temp-Ordner mit `untertitel.ass` + `fonts/` (keine Windows-Pfade
im Filter). Schriften: `cs2clipper/assets/fonts` (OFL, auch in der PyInstaller-Spec und package-data).
`whisper.py`: neuestes whisper.cpp-Release mit `whisper-bin-x64.zip` (per API gesucht, SHA-256 aus `digest`) + ggml-Modell (SHA-256 fest) nach
`%LOCALAPPDATA%\CS2Clipper\whisper`; Aufruf `-ml 1 -sow -oj` = ein Segment je Wort. `CS2CLIPPER_WHISPER_CLI`
/ `CS2CLIPPER_WHISPER_DIR` für Tests. Echter Test nur in Windows-CI (`CS2CLIPPER_SPEECH_WAV`, Windows-TTS).
GUI: `gui/tiktok_editor.py`, Einstellungen in Zustand `tiktok`, Wörter je Clip in `tiktok/<Name>.woerter.json`.

## Autopilot (`autopilot_signals.py`, `scenes.py`, `episode.py`, `episode_render.py`, `episode_vegas.py`)

```python
m = Material(job, limit=Videolänge, streams=Tonspuren, env=episode.levels(ffmpeg, src, job.start, job.duration), words=[])
ep = episode.plan([m, ...], Settings(minutes=10, tempo="normal"), (1920, 1080, "60/1"))   # reine Rechnung, ohne ffmpeg
ep.shots, ep.unused                           # Szenen in Reihenfolge, Weggelassenes mit Grund; Shot.why = Begründung
r = Renderer(arbeitsordner, ffmpeg);  r.render(ep, "folge.mp4", preview=False);  r.close()   # RenderError auf Deutsch
episode_vegas.export(ep, ordner, r)           # C#-Skript, PNG-Texte und EDL
```
Zeiten von Texten, Zooms und Wörtern sind Sekunden der Aufnahme, bei Karten ab 0. Jede Szene wird einzeln gerechnet
(MOV, H.264 + PCM, Bildzahl aus `Episode.frames`) und am Inhalt wiedererkannt, dann ohne Neukodieren verbunden. Alle
Szenen brauchen denselben Encoder, sonst passen sie nicht aneinander. Bild und Ton: `tests/core/test_episode.py`
misst Blitz und Piepser über mehrere Schnitte (Ton auf 12 ms, Bild auf ein halbes Bild genau).

Szenen ohne Notizen: `autopilot_signals.analyse(...)` liest die ganze Aufnahme (Minuten, Ergebnis über `scenes.save` /
`scenes.load` gemerkt) und liefert Ereignisse: eigene Kills/Assists und Tode aus dem Killfeed, neue Chatzeilen, laute
Stellen. `scenes.find(analysis, group)` macht daraus Szenen außerhalb der notierten Clips, `episode.found_job` bringt sie in
die Form eines Clips (`clip.line == 0`, `Shot.ref` beginnt mit `auto|`). `Material.events` sorgt auch bei notierten Clips
dafür, dass Kills nicht weggeschnitten werden, und schlägt Killfeed-Zooms vor.

`Shot.why` ist eine Liste von `Reason` mit `sure` (`sicher`, `wahrscheinlich`, `geraten`). Hat ein Grund ein `what`, schaltet
`Episode.toggle(uid, nr)` ihn ab oder an; `Shot.active(reason)` liest den Zustand aus der Szene selbst, darum stimmt er auch
nach Änderungen von Hand. Geratenes wird nur mit `Settings.guesses` gleich angewendet.

GUI: `gui/autopilot.py`, `gui/film_strip.py`, Stand in `folge_*.json`, Vorgaben in Einstellung `autopilot`.

## VEGAS-Importliste (`vegas.py`)

`write_group_edls(jobs, mode="clips"|"original", gap=0.0)` → je Video `<Video>_vegas[_original].txt`
(+ `_mit_vielleicht.txt`) im Clip-Ordner. VEGAS-EDL-Textformat (Semikolon, Millisekunden, Video Spur 1,
Ton Spur 0), Import über *Datei > Importieren > EDL-Textdatei*. `clips` verweist auf vorhandene Clipdateien,
`original` mit StreamStart auf die Aufnahme.

## Listen (`export.py`)

`write_all(doc, ordner)` → `clips_uebersicht.csv` (Excel, `;`), `losslesscut/<Video>.csv`, `probleme.txt`.

## Tests

`python -m pytest tests/core` (ffmpeg-Tests erzeugen kleine Testvideos per `lavfi`, werden ohne ffmpeg übersprungen).

## Zustand, neue Clips, Updates (`state.py`, `known.py`, `updates.py`)

```python
state.state_dir()                 # %APPDATA%\CS2Clipper (Windows), ~/.config/cs2clipper, oder CS2CLIPPER_STATE_DIR
state.get_setting(k, default); state.set_setting(k, v)   # settings.json, atomar, kaputte Datei = leer
state.setup_logging()             # cs2clipper.log im Zustandsordner, Logger "cs2clipper"

known = KnownClips.load()         # Stand vom letzten Lauf (known_clips.json); first_run -> nichts ist neu
known.new_clips(groups)           # set[id(clip)], Schlüssel: vkey(Name)|Start|Ende (unabhängig von Zeilen)
known.remember(groups)            # speichern (nur wenn neue Clips dazukamen), Vergleichsstand bleibt bis zum nächsten Start
known.mark_all_seen(groups)

times = CutTimes.load()           # cut_times.py, cut_times.json: Clipdatei -> Notiz-Zeiten beim Schneiden
times.check([(datei, clip), …])   # {id(clip): alte Zeiten} für geänderte; unbekannte Dateien werden gemerkt
times.cut(output, clip, previous) # nach dem Schneiden; previous = vorhandene Datei bei „neue Fassung“

updates.check(current, raise_errors=False) -> UpdateInfo | None   # blockiert (Netz), nur im Hintergrund
# liest /releases (nicht /latest, weil 0.x Pre-Releases sind); UpdateInfo.url = Setup.exe-Link
```
GUI: `CS2CLIPPER_NO_UPDATE_CHECK=1` schaltet die automatische Prüfung ab (Tests).

GUI-Sitzung (`gui/session.py`): `session.json` im Zustandsordner (Videos, Notizen, Freitext, Zielordner,
Optionen, manuelle Zuordnung, Fenstergeometrie, Tab). Start mit `--neu` lädt sie nicht.
Live-Neueinlesen (`gui/notes_watch.py`): `NotesWatcher` (QFileSystemWatcher auf Datei + Ordner, 400 ms Debounce,
erst stat, dann Hash) meldet nur echte Inhaltsänderungen; `ParseWorker` liest im Hintergrund. Nach eigenem
Schreiben `notes_watcher.remember(pfad)` aufrufen; zusätzlich ignoriert die GUI Dateien, deren Inhalt gleich
dem eingelesenen Stand ist.
